"""Application services: orchestration invokes this layer; adapters own business work."""

import hashlib
import json
import threading
from contextlib import ExitStack, contextmanager
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from pydantic import Field, ValidationError

from .adapters import build_adapters
from .billing import MeteredProvider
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
from .providers import build_provider
from .stages import STAGES
from .storage import ObjectStore, canonical_bytes

IMPLEMENTATION_VERSION = "0.3.1"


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
    content_budget_minor: int | None = Field(default=None, ge=0, le=10_000_000, strict=True)
    daily_budget_minor: int | None = Field(default=None, ge=0, le=10_000_000, strict=True)


class Engine:
    def __init__(
        self, data_dir: Path, config: RuntimeConfig | None = None, adapters=None, provider=None
    ):
        self.config = (config or RuntimeConfig()).validate()
        self.store = ObjectStore(data_dir / "objects")
        self.ledger = Ledger(data_dir / "registry" / "ledger.sqlite3")
        self._meters = []
        if adapters is None:
            needs_model = self.config.is_draft and any(
                getattr(self.config, name) == "real" for name in ("research_mode", "script_mode")
            )
            if needs_model:
                raw = provider if provider is not None else build_provider(self.config)
                provider = MeteredProvider(raw, self.ledger, self.store, self.config)
                self._meters.append(provider)
            self.adapters = build_adapters(self.config, provider=provider)
        else:
            self.adapters = dict(adapters)
            # Injected test adapters also traverse the same billing boundary.
            meters = {}
            for adapter in self.adapters.values():
                raw = getattr(adapter, "provider", None)
                if raw is not None:
                    meter = meters.setdefault(
                        id(raw), MeteredProvider(raw, self.ledger, self.store, self.config)
                    )
                    adapter.provider = meter
            self._meters = list(meters.values())
        self._slot = threading.Lock()

    @contextmanager
    def _keep_lease(self, req, token):
        done = threading.Event()

        def beat():
            while not done.wait(25):
                try:
                    self.ledger.heartbeat(req.task_id, token)
                except Exception:
                    break

        thread = threading.Thread(target=beat, daemon=True)
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join(timeout=2)

    def create_run(self, spec: RunInput) -> str:
        draft = self.config.is_draft
        content_budget = (
            self.config.content_budget_minor
            if spec.content_budget_minor is None
            else spec.content_budget_minor
        )
        daily_budget = (
            self.config.daily_budget_minor
            if spec.daily_budget_minor is None
            else spec.daily_budget_minor
        )
        if draft and (
            content_budget > self.config.content_budget_minor
            or daily_budget > self.config.daily_budget_minor
        ):
            raise WorkflowError(
                "E_BUDGET", "Requested budget exceeds the operator-approved ceiling"
            )
        content_budget, daily_budget = (content_budget, daily_budget) if draft else (0, 0)
        config = spec.model_dump() | {
            "content_budget_minor": content_budget,
            "daily_budget_minor": daily_budget,
            "runtime": self.config.snapshot(),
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
                "budget": content_budget,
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
                max_cost=Money(
                    amount_minor=content_budget if draft and "WF01" <= sid <= "WF03" else 0
                ),
                allowed_side_effects=list(DRAFT_ALLOWED_EFFECTS)
                if draft and "WF01" <= sid <= "WF03"
                else [],
                output_namespace=f"runs/{run_id}/{sid}",
            )
            for sid in STAGES
        ]
        run_id = self.ledger.create_run(spec.schedule_key, digest, config, requests)
        if draft:
            self.ledger.configure_budget(f"content:{run_id}", content_budget)
            self.ledger.configure_budget(self._daily_scope(), daily_budget)
        return run_id

    def _daily_scope(self) -> str:
        return f"daily:{utcnow().date().isoformat()}"

    def _run_adapter(self, req: TaskRequest):
        from .providers import ProviderCallError

        if not self.config.is_draft:
            if req.allowed_side_effects or req.max_cost.amount_minor:
                raise WorkflowError("E_OFFLINE_ONLY", "Fixture mode refuses external effects")
        elif any(effect not in DRAFT_ALLOWED_EFFECTS for effect in req.allowed_side_effects):
            raise WorkflowError(
                "E_CAPABILITY_UNCONFIGURED", "Unauthorized side effect in draft mode"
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
                raise WorkflowError("E_REF_MISMATCH", "Cross-run input is not allowed")
            inputs[envelope.stage_id] = envelope
        if req.stage_id != "WF11" and set(inputs) != set(STAGES[req.stage_id].dependencies):
            raise WorkflowError("E_DEPENDENCIES", "Required stage inputs are missing or unexpected")
        config = self.ledger.snapshot(req.run_id)["config"]
        if config.get("environment", "fixture") != self.config.environment:
            raise WorkflowError("E_RUNTIME_CONFIG", "Run environment differs from current runtime")
        frozen = config.get("runtime")
        if frozen is not None and frozen != self.config.snapshot():
            raise WorkflowError("E_RUNTIME_CONFIG", "Runtime changed; create a new run instead")
        if self.config.is_draft and frozen is None:
            raise WorkflowError(
                "E_RUNTIME_CONFIG", "Legacy draft lacks a frozen runtime; create a new run"
            )
        out, error, checks = None, None, []
        try:
            with ExitStack() as stack:
                for meter in self._meters:
                    stack.enter_context(meter.bind(req))
                out = self.adapters[req.stage_id].execute(req, inputs, self.store, config)
            error, checks = out.error, out.checks
        except ProviderCallError:
            error = StageError(
                code="E_PROVIDER_UNKNOWN",
                category="runtime",
                retryable=False,
                message="Provider outcome requires reconciliation",
            )
        except WorkflowError as exc:
            error = StageError(
                code=exc.code,
                category="budget" if "BUDGET" in exc.code else "runtime",
                retryable=False,
                message=str(exc),
            )
        except Exception:
            error = StageError(
                code="E_ADAPTER_FAILURE",
                category="runtime",
                retryable=False,
                message="Adapter failed; inspect sanitized diagnostics",
            )
        cost_minor, cost_status, calls, overrun = self.ledger.task_cost(req.task_id)
        effects = [
            SideEffect(
                kind="generate_paid",
                provider=c["provider"],
                request_key=c["request_key"],
                external_id=c["provider_job_id"],
                state="unknown" if c["cost_status"] == "unknown" else "confirmed",
                observed_at=utcnow(),
            )
            for c in calls
        ]
        if out and out.cost_unknown:
            cost_minor, cost_status = None, "unknown"
        if out and out.generations and not calls:
            # A claimed generation without a gateway intent has no trustworthy cost evidence.
            cost_minor, cost_status = None, "unknown"
        if cost_status == "unknown":
            error = StageError(
                code="E_PROVIDER_UNKNOWN",
                category="runtime",
                retryable=False,
                message="Unresolved model call or unmetered generation; reconcile",
            )
        if overrun:
            error = StageError(
                code="E_BUDGET_OVERRUN",
                category="budget",
                retryable=False,
                message="Actual liability exceeds reservation; recorded in full",
            )
        required = {
            "WF01": {"sources_accessible", "evidence_links"},
            "WF02": {"core_claims_resolved", "evidence_bound"},
            "WF03": {
                "facts_bound",
                "qualifiers_preserved",
                "narration_consistent",
                "dossier_current",
            },
        }
        mode_name = {
            "WF01": "research_mode",
            "WF02": "verification_mode",
            "WF03": "script_mode",
        }.get(req.stage_id)
        if (
            not error
            and self.config.is_draft
            and mode_name
            and getattr(self.config, mode_name) == "real"
            and not required[req.stage_id] <= {c.check_id for c in checks}
        ):
            error = StageError(
                code="E_HARD_CHECK",
                category="contract",
                retryable=False,
                message="Required business checks are missing",
            )
        if not error and any(c.status != "pass" for c in checks if c.severity != "minor"):
            error = StageError(
                code="E_HARD_CHECK",
                category="contract",
                retryable=False,
                message="Required business checks did not pass",
            )
        return error, checks, out, None, cost_minor, cost_status, effects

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
                with self._keep_lease(req, token):
                    (error, checks, out, _reservation_id, cost_minor, cost_status, effects) = (
                        self._run_adapter(req)
                    )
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
                if cost_status != "unknown" and cost_minor is not None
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

    def export_script(self, run_id: str, output_dir: Path):
        """Export the exact current draft and its hashed Markdown view, without overwrites."""
        from .contracts import ArtifactRef, BlobRef

        snapshot = self.ledger.snapshot(run_id)
        task = next(t for t in snapshot["tasks"] if t["stage_id"] == "WF03")
        if task["state"] != "succeeded" or not task["result"]:
            raise WorkflowError("E_NOT_READY", "No successful script is available")
        ref = ArtifactRef.model_validate(task["result"]["output_refs"][0])
        if not self.ledger.is_current(ref):
            raise WorkflowError("E_INPUT_INVALIDATED", "Script is no longer current")
        envelope = self.store.load(ref)
        markdown_ref = BlobRef.model_validate(
            envelope.payload["publication_draft"]["markdown_view_ref"]
        )
        markdown = self.store.read(markdown_ref.uri, markdown_ref.sha256)
        output_dir = Path(output_dir)
        paths = [output_dir / "ScriptPackage.json", output_dir / "script.md"]
        if any(p.exists() or p.is_symlink() for p in paths):
            raise WorkflowError("E_OUTPUT_EXISTS", "Export refuses to overwrite existing files")
        output_dir.mkdir(parents=True, exist_ok=True)
        with paths[0].open("xb") as f:
            f.write(canonical_bytes(envelope.model_dump(mode="json")))
        with paths[1].open("xb") as f:
            f.write(markdown)
        return {"artifact_id": ref.artifact_id, "files": [str(p) for p in paths]}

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
