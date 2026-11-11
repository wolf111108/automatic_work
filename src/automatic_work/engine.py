"""Application services: orchestration invokes this layer; adapters own business work."""

import hashlib
import json
import threading
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from pydantic import Field, ValidationError

from .adapters import build_adapters
from .config import DRAFT_ALLOWED_EFFECTS, FIXTURE, RuntimeConfig
from .contracts import (
    ArtifactEnvelope,
    CheckResult,
    Contract,
    Money,
    Producer,
    SideEffect,
    StageError,
    StageResult,
    TaskRequest,
    Validation,
    utcnow,
)
from .errors import WorkflowError
from .ledger import Ledger
from .stages import STAGES
from .storage import ObjectStore, canonical_bytes

IMPLEMENTATION_VERSION = "0.3.0"


def cost_content_id(content_id: str, draft: bool) -> str:
    # content_id stays stable across rework; in draft it carries the same uuid.
    return content_id


class RunInput(Contract):
    schedule_key: str = Field(min_length=1, max_length=128)
    objective: str = Field(default="验证离线工作流骨架", min_length=1, max_length=2000)
    deadline_minutes: int = Field(default=60, ge=1, le=1440, strict=True)
    # Draft-mode inputs: explicit topic and read-only source locations.
    topic: str | None = Field(default=None, min_length=1, max_length=500)
    sources: list[str] = Field(default_factory=list, max_length=20)
    content_budget_minor: int = Field(default=0, ge=0, le=10_000_000, strict=True)
    daily_budget_minor: int = Field(default=0, ge=0, le=10_000_000, strict=True)


class Engine:
    def __init__(self, data_dir: Path, config: RuntimeConfig | None = None, adapters=None):
        self.config = (config or RuntimeConfig()).validate()
        self.store = ObjectStore(data_dir / "objects")
        self.ledger = Ledger(data_dir / "registry" / "ledger.sqlite3")
        self.adapters = adapters if adapters is not None else build_adapters(self.config)
        # One synchronous offline slot. Never hold this across a remote provider job.
        self._slot = threading.Lock()

    def create_run(self, spec: RunInput) -> str:
        draft = self.config.is_draft
        config = spec.model_dump() | {
            "environment": "draft" if draft else FIXTURE,
            "publish_mode": "dry_run",
        }
        digest = hashlib.sha256(canonical_bytes(config)).hexdigest()
        run_id, content_id = str(uuid4()), str(uuid4())
        policy = self.store.snapshot(
            "offline-policy",
            {
                "schema_version": "1.0.0",
                "effects": list(DRAFT_ALLOWED_EFFECTS) if draft else [],
                "budget": spec.content_budget_minor if draft else 0,
            },
        )
        strategy = self.store.snapshot("offline-strategy", config)
        memory = self.store.snapshot("empty-memory", {"records": []})
        capability = self.store.snapshot(
            "offline-capabilities",
            {
                "network": draft and self.config.fetch_enabled,
                "publish": False,
                "stages": ["WF00", "WF01", "WF02", "WF03"] if draft else ["WF00", "WF01"],
                "research_mode": self.config.research_mode,
                "verification_mode": self.config.verification_mode,
                "script_mode": self.config.script_mode,
            },
        )
        content_budget = spec.content_budget_minor or (
            self.config.content_budget_minor if draft else 0
        )
        requests = [
            TaskRequest(
                task_id=str(uuid4()),
                run_id=run_id,
                content_id=cost_content_id(content_id, draft),
                stage_id=sid,
                input_refs=[],
                policy_bundle_ref=policy,
                strategy_ref=strategy,
                memory_snapshot_ref=memory,
                capability_snapshot_ref=capability,
                idempotency_key=f"{run_id}:{sid}",
                attempt=1,
                max_attempts=3,
                deadline_at=utcnow() + timedelta(minutes=spec.deadline_minutes),
                budget_reservation_id=None,
                max_cost=Money(amount_minor=content_budget if draft and sid != "WF00" else 0),
                allowed_side_effects=list(DRAFT_ALLOWED_EFFECTS) if draft and sid != "WF00" else [],
                output_namespace=f"runs/{run_id}/{sid}",
            )
            for sid in STAGES
        ]
        run_id = self.ledger.create_run(spec.schedule_key, digest, config, requests)
        daily = spec.daily_budget_minor or (self.config.daily_budget_minor if draft else 0)
        if draft and content_budget:
            self.ledger.configure_budget(f"content:{run_id}", content_budget)
        if draft and daily:
            self.ledger.configure_budget(self._daily_scope(), daily)
        return run_id

    def _daily_scope(self) -> str:
        return f"daily:{utcnow().date().isoformat()}"

    def _run_adapter(self, req: TaskRequest):
        """Authorize, reserve budget, execute the adapter and settle costs.

        Returns (error, checks, out, reservation_id, cost_minor, cost_status,
        effects). Unknown paid outcomes keep the reservation occupied and are
        reported as unknown, never settled as zero.
        """
        from .providers import ProviderCallError

        # Capability gate: fixture keeps the v0.2.0 hard refusal; draft only
        # ever grants read-only fetch and paid generation. Publishing is not
        # grantable here in any environment.
        if not self.config.is_draft:
            if req.allowed_side_effects or req.max_cost.amount_minor:
                raise WorkflowError(
                    "E_OFFLINE_ONLY", "This runtime only executes zero-cost offline adapters"
                )
        else:
            illegal = [e for e in req.allowed_side_effects if e not in DRAFT_ALLOWED_EFFECTS]
            if illegal:
                raise WorkflowError(
                    "E_CAPABILITY_UNCONFIGURED",
                    f"Side effects not granted in draft mode: {','.join(illegal)}",
                )

        self.store.verify_nested(req.model_dump(mode="json"))
        inputs = {}
        for ref in req.input_refs:
            if not self.ledger.is_current(ref):
                raise WorkflowError(
                    "E_INPUT_INVALIDATED", "Input reference is not registered and current"
                )
            envelope = self.store.load(ref)
            if envelope.run_id != req.run_id or envelope.content_id != req.content_id:
                raise WorkflowError(
                    "E_REF_MISMATCH", "Cross-run inputs need an explicit analysis-run adapter"
                )
            inputs[envelope.stage_id] = envelope
        expected = set(STAGES[req.stage_id].dependencies)
        if req.stage_id != "WF11" and set(inputs) != expected:
            raise WorkflowError("E_DEPENDENCIES", "Required stage inputs are missing or unexpected")

        reservation_id = None
        if req.max_cost.amount_minor:
            reservation_id = f"reserve:{req.task_id}:{req.attempt}"
            self.ledger.reserve(
                reservation_id,
                f"content:{req.run_id}",
                self._daily_scope(),
                req.max_cost.amount_minor,
            )
            req.budget_reservation_id = reservation_id
        elif "generate_paid" in req.allowed_side_effects:
            # Paid authority without any budget: block on budget before running.
            raise WorkflowError("E_BUDGET", "Paid generation requires a positive approved budget")

        config = self.ledger.snapshot(req.run_id)["config"]
        try:
            out = self.adapters[req.stage_id].execute(req, inputs, self.store, config)
        except ProviderCallError as exc:
            # A paid call timed out: outcome may have been billed. Record unknown
            # cost (keep the reservation) and an unknown side effect to reconcile.
            if reservation_id:
                self.ledger.settle(reservation_id, None)
            effects = [
                SideEffect(
                    kind="generate_paid",
                    provider=self.config.llm_provider,
                    request_key=f"{req.task_id}:{req.attempt}",
                    external_id=None,
                    state="unknown",
                    observed_at=utcnow(),
                )
            ]
            error = StageError(
                code="E_PROVIDER_TIMEOUT",
                category="runtime",
                retryable=False,
                message=str(exc),
            )
            return error, [], None, reservation_id, None, "unknown", effects

        error, checks = out.error, out.checks
        if error is None and any(c.status != "pass" for c in checks if c.severity != "minor"):
            error = StageError(
                code="E_HARD_CHECK",
                category="contract",
                retryable=False,
                message="Required stage checks did not pass",
            )

        effects = list(out.side_effects)
        cost_minor, cost_status = 0, "confirmed"
        for record in out.generations:
            self.ledger.record_provider_call(
                request_key=record.provider_job_id or f"{req.task_id}:{record.prompt_digest[:16]}",
                run_id=req.run_id,
                task_id=req.task_id,
                stage_id=req.stage_id,
                provider=record.provider,
                model=record.model_or_tool,
                provider_job_id=record.provider_job_id,
                input_tokens=int(record.parameters.get("usage_input_tokens", 0)),
                output_tokens=int(record.parameters.get("usage_output_tokens", 0)),
                cost_minor=record.usage_cost.amount_minor if record.usage_cost else None,
                cost_status=record.cost_status,
                reservation_id=reservation_id,
                prompt_digest=record.prompt_digest,
            )
            if record.cost_status == "unknown":
                cost_status = "unknown"
            else:
                cost_minor += record.usage_cost.amount_minor if record.usage_cost else 0
        if out.cost_unknown:
            cost_status = "unknown"

        if reservation_id:
            if cost_status == "unknown":
                # Unknown cost keeps occupying the reservation until reconciliation.
                self.ledger.settle(reservation_id, None)
            else:
                self.ledger.settle(reservation_id, min(cost_minor, req.max_cost.amount_minor))
        return error, checks, out, reservation_id, cost_minor, cost_status, effects

    def execute(self, task_id: str) -> StageResult:
        with self._slot:
            task = self.ledger.task(task_id)
            if task["result"] is not None and task["state"] in ("succeeded", "blocked", "failed"):
                result = StageResult.model_validate(task["result"])
                for ref in result.output_refs:
                    if not self.ledger.is_current(ref):
                        raise WorkflowError(
                            "E_INPUT_INVALIDATED", "Cached output is no longer current"
                        )
                    self.store.load(ref)
                return result
            req, token = self.ledger.claim(task_id)
            refs = []
            checks = []
            error = None
            effects: list[SideEffect] = []
            cost_minor: int | None = 0
            cost_status = "confirmed"
            out = None
            try:
                (
                    error,
                    checks,
                    out,
                    _reservation_id,
                    cost_minor,
                    cost_status,
                    effects,
                ) = self._run_adapter(req)
                if error is None:
                    checks.append(
                        CheckResult(
                            check_id="contract",
                            status="pass",
                            severity="critical",
                            evidence_refs=req.input_refs,
                            measured_value=None,
                            expected_rule="schema 1.x",
                            reason="Structural validation only; no business authorization implied",
                            checker=f"runtime-{IMPLEMENTATION_VERSION}",
                            checked_at=utcnow(),
                        )
                    )
                    artifact = ArtifactEnvelope(
                        artifact_type=STAGES[req.stage_id].artifact_type,
                        artifact_id=str(uuid4()),
                        revision=1,
                        run_id=req.run_id,
                        content_id=req.content_id,
                        stage_id=req.stage_id,
                        created_at=utcnow(),
                        producer=Producer(
                            role=STAGES[req.stage_id].role,
                            agent_id=f"{self.config.environment}-{req.stage_id}",
                            implementation_version=IMPLEMENTATION_VERSION,
                        ),
                        input_refs=req.input_refs,
                        policy_bundle_ref=req.policy_bundle_ref,
                        strategy_ref=req.strategy_ref,
                        memory_snapshot_ref=req.memory_snapshot_ref,
                        skill_refs=[],
                        payload=out.payload,
                        attachments=[],
                        validation=Validation(
                            schema_valid=True,
                            checked_at=utcnow(),
                            validator_version=IMPLEMENTATION_VERSION,
                            report_ref=None,
                        ),
                        data_classification="internal",
                        audit_refs=[],
                    )
                    refs = [self.store.artifact(artifact)]
            except (WorkflowError, ValidationError) as exc:
                error = StageError(
                    code=exc.code if isinstance(exc, WorkflowError) else "E_CONTRACT",
                    category="integrity" if isinstance(exc, WorkflowError) else "contract",
                    retryable=False,
                    message=str(exc)
                    if isinstance(exc, WorkflowError)
                    else "Adapter returned an invalid contract",
                )
                refs = []
            except Exception:
                # Do not copy exception text; SDK exceptions may contain credentials.
                error = StageError(
                    code="E_ADAPTER_FAILURE",
                    category="runtime",
                    retryable=False,
                    message="Adapter failed; inspect local diagnostics",
                )
                refs = []
            unknown = cost_status == "unknown" or any(e.state == "unknown" for e in effects)
            result = StageResult(
                task_id=req.task_id,
                run_id=req.run_id,
                stage_id=req.stage_id,
                attempt=req.attempt,
                result_status="blocked" if error else "succeeded",
                output_refs=refs,
                checks=checks,
                cost=Money(amount_minor=cost_minor)
                if cost_status == "confirmed" and cost_minor is not None
                else None,
                cost_status=cost_status,
                side_effects=effects,
                error=error,
                next_action="reconcile"
                if unknown
                else "await_capability"
                if error and error.category == "capability"
                else "stop"
                if error
                else "continue",
                completed_at=utcnow(),
            )
            self.ledger.complete(req, token, result)
            return result

    def advance(self, run_id: str):
        snapshot = self.ledger.snapshot(run_id)
        if snapshot["stopped"]:
            return snapshot
        ready = next((t for t in snapshot["tasks"] if t["state"] == "ready"), None)
        if ready:
            self.execute(ready["task_id"])
        return self.ledger.snapshot(run_id)

    def demo(self, spec: RunInput):
        run_id = self.create_run(spec)
        for _ in range(len(STAGES)):
            snapshot = self.advance(run_id)
            if not any(t["state"] == "ready" for t in snapshot["tasks"]):
                return snapshot
        return snapshot

    def draft(self, spec: RunInput):
        """Create a draft run and advance WF00-WF03 to a terminal-ish state.

        Stops as soon as no task is ready (blocked/waiting downstream tasks stay
        put) and returns the snapshot plus a per-stage summary for operators.
        """
        run_id = self.create_run(spec)
        for _ in range(len(STAGES)):
            snapshot = self.advance(run_id)
            if not any(t["state"] == "ready" for t in snapshot["tasks"]):
                break
        summary = []
        for task in snapshot["tasks"]:
            result = task.get("result") or {}
            error = (result.get("error") or {}).get("code")
            summary.append(
                {
                    "stage_id": task["stage_id"],
                    "state": task["state"],
                    "error": error,
                    "artifact": bool(result.get("output_refs")),
                }
            )
        return {
            "run_id": run_id,
            "status": snapshot["status"],
            "stages": summary,
            "provider_calls": self.ledger.provider_calls(run_id),
        }

    def request_archive(self, run_id: str):
        # Operator/event-triggered and idempotent; archive events never trigger themselves.
        with self.ledger.transaction() as db:
            row = db.execute(
                "SELECT * FROM tasks WHERE run_id=? AND stage_id='WF11'", (run_id,)
            ).fetchone()
            if not row:
                raise WorkflowError("E_NOT_FOUND", "Run does not exist")
            if row["state"] == "planned":
                refs = [
                    json.loads(r[0])
                    for r in db.execute(
                        "SELECT ref FROM artifacts WHERE valid=1 AND task_id IN (SELECT task_id FROM tasks WHERE run_id=? AND stage_id!='WF11')",
                        (run_id,),
                    )
                ]
                req = TaskRequest.model_validate_json(row["request"])
                req.input_refs = refs
                db.execute(
                    "UPDATE tasks SET state='ready',request=? WHERE task_id=?",
                    (req.model_dump_json(), req.task_id),
                )
            return row["task_id"]
