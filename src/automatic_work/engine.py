"""Application services: orchestration invokes this layer; adapters own business work."""

import hashlib
import json
import threading
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from pydantic import Field, ValidationError

from .adapters import offline_adapters
from .contracts import (
    ArtifactEnvelope,
    CheckResult,
    Contract,
    Money,
    Producer,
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


class RunInput(Contract):
    schedule_key: str = Field(min_length=1, max_length=128)
    objective: str = Field(default="验证离线工作流骨架", min_length=1, max_length=2000)
    deadline_minutes: int = Field(default=60, ge=1, le=1440, strict=True)


class Engine:
    def __init__(self, data_dir: Path):
        self.store = ObjectStore(data_dir / "objects")
        self.ledger = Ledger(data_dir / "registry" / "ledger.sqlite3")
        self.adapters = offline_adapters()
        # One synchronous offline slot. Never hold this across a remote provider job.
        self._slot = threading.Lock()

    def create_run(self, spec: RunInput) -> str:
        config = spec.model_dump() | {"environment": "fixture", "publish_mode": "dry_run"}
        digest = hashlib.sha256(canonical_bytes(config)).hexdigest()
        run_id, content_id = str(uuid4()), str(uuid4())
        policy = self.store.snapshot(
            "offline-policy", {"schema_version": "1.0.0", "effects": [], "budget": 0}
        )
        strategy = self.store.snapshot("offline-strategy", config)
        memory = self.store.snapshot("empty-memory", {"records": []})
        capability = self.store.snapshot(
            "offline-capabilities", {"network": False, "publish": False, "stages": ["WF00", "WF01"]}
        )
        requests = [
            TaskRequest(
                task_id=str(uuid4()),
                run_id=run_id,
                content_id=content_id,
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
                max_cost=Money(amount_minor=0),
                allowed_side_effects=[],
                output_namespace=f"runs/{run_id}/{sid}",
            )
            for sid in STAGES
        ]
        return self.ledger.create_run(spec.schedule_key, digest, config, requests)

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
            try:
                if req.allowed_side_effects or req.max_cost.amount_minor:
                    raise WorkflowError(
                        "E_OFFLINE_ONLY", "This runtime only executes zero-cost offline adapters"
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
                            "E_REF_MISMATCH",
                            "Cross-run inputs need an explicit analysis-run adapter",
                        )
                    inputs[envelope.stage_id] = envelope
                expected = set(STAGES[req.stage_id].dependencies)
                if req.stage_id != "WF11" and set(inputs) != expected:
                    raise WorkflowError(
                        "E_DEPENDENCIES", "Required stage inputs are missing or unexpected"
                    )
                config = self.ledger.snapshot(req.run_id)["config"]
                out = self.adapters[req.stage_id].execute(req, inputs, self.store, config)
                error, checks = out.error, out.checks
                if error is None and any(
                    c.status != "pass" for c in checks if c.severity != "minor"
                ):
                    error = StageError(
                        code="E_HARD_CHECK",
                        category="contract",
                        retryable=False,
                        message="Required stage checks did not pass",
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
                            checker="runtime-0.2.0",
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
                            agent_id=f"offline-{req.stage_id}",
                            implementation_version="0.2.0",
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
                            validator_version="0.2.0",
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
                    message="Offline adapter failed; inspect local diagnostics",
                )
                refs = []
            result = StageResult(
                task_id=req.task_id,
                run_id=req.run_id,
                stage_id=req.stage_id,
                attempt=req.attempt,
                result_status="blocked" if error else "succeeded",
                output_refs=refs,
                checks=checks,
                cost=Money(amount_minor=0),
                cost_status="confirmed",
                side_effects=[],
                error=error,
                next_action="await_capability"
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
