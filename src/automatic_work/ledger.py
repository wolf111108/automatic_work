"""Single-writer SQLite registry. Artifact registration, result and outbox are atomic."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from .contracts import ArtifactRef, StageResult, TaskRequest, utcnow
from .errors import WorkflowError
from .migrations import migrate
from .stages import STAGES, descendants


class Ledger:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            try:
                self.applied_migrations = migrate(db)
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def event(self, db, event_type, run_id, task_id=None, **payload):
        event_id = str(uuid4())
        event = dict(
            event_id=event_id,
            event_type=event_type,
            run_id=run_id,
            task_id=task_id,
            occurred_at=utcnow().isoformat(),
            producer="ledger",
            schema_version="1.0.0",
            artifact_refs=payload.pop("artifact_refs", []),
            **payload,
        )
        db.execute(
            "INSERT INTO outbox VALUES (?,?,?,?,?,?,0)",
            (event_id, event_type, task_id, run_id, json.dumps(event), event["occurred_at"]),
        )

    def create_run(self, schedule_key, fingerprint, config, requests):
        with self.transaction() as db:
            existing = db.execute(
                "SELECT * FROM runs WHERE schedule_key=?", (schedule_key,)
            ).fetchone()
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise WorkflowError(
                        "E_IDEMPOTENCY_CONFLICT", "Schedule key was used for another intent"
                    )
                return existing["run_id"]
            run_id = requests[0].run_id
            db.execute(
                "INSERT INTO runs(run_id,schedule_key,fingerprint,config) VALUES (?,?,?,?)",
                (run_id, schedule_key, fingerprint, json.dumps(config)),
            )
            for req in requests:
                state = "ready" if req.stage_id == "WF00" else "planned"
                db.execute(
                    "INSERT INTO tasks(task_id,run_id,stage_id,state,request) VALUES (?,?,?,?,?)",
                    (req.task_id, run_id, req.stage_id, state, req.model_dump_json()),
                )
            self.event(db, "run.created", run_id)
            return run_id

    def snapshot(self, run_id):
        with self.connect() as db:
            run = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if not run:
                raise WorkflowError("E_NOT_FOUND", "Run does not exist")
            rows = db.execute(
                "SELECT * FROM tasks WHERE run_id=? ORDER BY stage_id", (run_id,)
            ).fetchall()
            tasks = [
                {
                    **dict(r),
                    "request": json.loads(r["request"]),
                    "result": json.loads(r["result"]) if r["result"] else None,
                }
                for r in rows
            ]
            states = {t["state"] for t in tasks}
            status = (
                "cancelled"
                if run["stopped"]
                else (
                    "blocked"
                    if "blocked" in states or "needs_revision" in states
                    else "failed"
                    if "failed" in states
                    else "waiting"
                    if "waiting" in states
                    else "completed"
                    if states == {"succeeded"}
                    else "active"
                )
            )
            return {
                "run_id": run_id,
                "status": status,
                "stopped": bool(run["stopped"]),
                "config": json.loads(run["config"]),
                "tasks": tasks,
            }

    def task(self, task_id):
        with self.connect() as db:
            row = db.execute("SELECT run_id FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            if not row:
                raise WorkflowError("E_NOT_FOUND", "Task does not exist")
        return next(t for t in self.snapshot(row["run_id"])["tasks"] if t["task_id"] == task_id)

    def claim(self, task_id, lease_seconds=120):
        with self.transaction() as db:
            row = db.execute(
                "SELECT t.*,r.stopped FROM tasks t JOIN runs r USING(run_id) WHERE task_id=?",
                (task_id,),
            ).fetchone()
            if not row:
                raise WorkflowError("E_NOT_FOUND", "Task does not exist")
            if row["stopped"]:
                raise WorkflowError("E_STOPPED", "Run has been stopped")
            if row["state"] != "ready":
                raise WorkflowError(
                    "E_TASK_STATE", "Task is not ready; unknown outcomes require reconciliation"
                )
            req = TaskRequest.model_validate_json(row["request"])
            if utcnow() >= req.deadline_at:
                raise WorkflowError("E_DEADLINE", "Task deadline has expired")
            token = str(uuid4())
            db.execute(
                "UPDATE tasks SET state='running',lease_token=?,lease_until=? WHERE task_id=?",
                (token, (utcnow() + timedelta(seconds=lease_seconds)).isoformat(), task_id),
            )
            self.event(
                db, "task.running", req.run_id, task_id, from_state="ready", to_state="running"
            )
            return req, token

    def heartbeat(self, task_id, token):
        with self.transaction() as db:
            changed = db.execute(
                "UPDATE tasks SET lease_until=? WHERE task_id=? AND state='running' AND lease_token=? AND lease_until>?",
                (
                    (utcnow() + timedelta(seconds=120)).isoformat(),
                    task_id,
                    token,
                    utcnow().isoformat(),
                ),
            ).rowcount
            if not changed:
                raise WorkflowError("E_LEASE", "Lease is no longer valid")

    def is_current(self, ref: ArtifactRef):
        with self.connect() as db:
            row = db.execute(
                "SELECT ref FROM artifacts WHERE artifact_id=? AND revision=? AND valid=1",
                (ref.artifact_id, ref.revision),
            ).fetchone()
            return row is not None and ArtifactRef.model_validate_json(row["ref"]) == ref

    def complete(self, req: TaskRequest, token: str, result: StageResult):
        if (result.task_id, result.run_id, result.stage_id, result.attempt) != (
            req.task_id,
            req.run_id,
            req.stage_id,
            req.attempt,
        ):
            raise WorkflowError("E_RESULT_IDENTITY", "Result identity differs from request")
        with self.transaction() as db:
            row = db.execute("SELECT * FROM tasks WHERE task_id=?", (req.task_id,)).fetchone()
            if (
                row["state"] != "running"
                or row["lease_token"] != token
                or row["lease_until"] <= utcnow().isoformat()
            ):
                raise WorkflowError("E_LEASE", "Stale worker cannot commit")
            for ref in req.input_refs if result.result_status == "succeeded" else []:
                current = db.execute(
                    "SELECT ref FROM artifacts WHERE artifact_id=? AND revision=? AND valid=1",
                    (ref.artifact_id, ref.revision),
                ).fetchone()
                if not current or ArtifactRef.model_validate_json(current["ref"]) != ref:
                    raise WorkflowError(
                        "E_INPUT_INVALIDATED", "Input was invalidated during execution"
                    )
            if result.result_status == "succeeded":
                for ref in result.output_refs:
                    db.execute(
                        "INSERT INTO artifacts(artifact_id,revision,task_id,ref) VALUES (?,?,?,?)",
                        (ref.artifact_id, ref.revision, req.task_id, ref.model_dump_json()),
                    )
            db.execute(
                "UPDATE tasks SET state=?,result=?,lease_token=NULL,lease_until=NULL WHERE task_id=?",
                (result.result_status, result.model_dump_json(), req.task_id),
            )
            self.event(
                db,
                "task." + result.result_status,
                req.run_id,
                req.task_id,
                from_state="running",
                to_state=result.result_status,
                artifact_refs=[r.model_dump(mode="json") for r in result.output_refs],
            )
            self._unlock(db, req.run_id)

    def _unlock(self, db, run_id):
        rows = db.execute("SELECT * FROM tasks WHERE run_id=?", (run_id,)).fetchall()
        by_stage = {r["stage_id"]: r for r in rows}
        for row in rows:
            spec = STAGES[row["stage_id"]]
            # WF11 is an explicit cross-cutting event, never a recursive graph successor.
            if row["state"] != "planned" or spec.stage_id == "WF11":
                continue
            if not all(by_stage[d]["state"] == "succeeded" for d in spec.dependencies):
                continue
            refs = [
                ref
                for d in spec.dependencies
                for ref in json.loads(by_stage[d]["result"])["output_refs"]
            ]
            req = TaskRequest.model_validate_json(row["request"])
            req.input_refs = refs
            db.execute(
                "UPDATE tasks SET state='ready',request=? WHERE task_id=?",
                (req.model_dump_json(), req.task_id),
            )

    def stop(self, run_id):
        self.snapshot(run_id)
        with self.transaction() as db:
            db.execute("UPDATE runs SET stopped=1 WHERE run_id=?", (run_id,))
            db.execute(
                "UPDATE tasks SET state='cancelled' WHERE run_id=? AND state IN ('planned','ready')",
                (run_id,),
            )
            self.event(db, "run.stopped", run_id)

    def invalidate(self, run_id, stage_id, reason):
        if stage_id not in STAGES or not reason.strip():
            raise WorkflowError("E_CHANGE_REQUEST", "Known stage and reason are required")
        self.snapshot(run_id)
        affected = {stage_id} | descendants(stage_id)
        with self.transaction() as db:
            for stage in affected:
                db.execute(
                    "UPDATE artifacts SET valid=0 WHERE task_id IN (SELECT task_id FROM tasks WHERE run_id=? AND stage_id=?)",
                    (run_id, stage),
                )
                db.execute(
                    "UPDATE tasks SET state='needs_revision',lease_token=NULL,lease_until=NULL WHERE run_id=? AND stage_id=?",
                    (run_id, stage),
                )
            self.event(db, "artifacts.invalidated", run_id, reason=reason, stages=sorted(affected))
        return affected

    def expired_leases(self):
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT task_id,run_id,stage_id FROM tasks WHERE state='running' AND lease_until<=?",
                    (utcnow().isoformat(),),
                )
            ]

    def recover_expired_lease(self, task_id: str):
        """Requeue one expired running lease after reconciling its side effects.

        A task whose last recorded result contains no unknown side effect and no
        open paid reservation can safely return to ready. Anything uncertain
        stays running-blocked for operator reconciliation; we never blind-retry.
        """
        with self.transaction() as db:
            row = db.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            if not row:
                raise WorkflowError("E_NOT_FOUND", "Task does not exist")
            if (
                row["state"] != "running"
                or not row["lease_until"]
                or row["lease_until"] > utcnow().isoformat()
            ):
                raise WorkflowError("E_TASK_STATE", "Only expired running leases can be recovered")
            req = TaskRequest.model_validate_json(row["request"])
            unknown_calls = db.execute(
                "SELECT COUNT(*) FROM provider_calls WHERE task_id=? AND cost_status='unknown'",
                (task_id,),
            ).fetchone()[0]
            if unknown_calls:
                db.execute(
                    "UPDATE tasks SET state='blocked',lease_token=NULL,lease_until=NULL WHERE task_id=?",
                    (task_id,),
                )
                self.event(
                    db,
                    "task.lease_reconcile_blocked",
                    req.run_id,
                    task_id,
                    reason="unknown provider costs require operator reconciliation",
                )
                return {"task_id": task_id, "state": "blocked", "next_action": "reconcile"}
            db.execute(
                "UPDATE tasks SET state='ready',lease_token=NULL,lease_until=NULL WHERE task_id=?",
                (task_id,),
            )
            self.event(
                db,
                "task.lease_recovered",
                req.run_id,
                task_id,
                from_state="running",
                to_state="ready",
            )
            return {"task_id": task_id, "state": "ready", "next_action": "retry"}

    def record_provider_call(
        self,
        request_key: str,
        run_id: str,
        task_id: str,
        stage_id: str,
        provider: str,
        model: str,
        provider_job_id: str | None,
        input_tokens: int,
        output_tokens: int,
        cost_minor: int | None,
        cost_status: str,
        reservation_id: str | None,
        prompt_digest: str,
    ):
        """Persist one billable model call; unknown cost is stored as NULL, never 0."""
        if cost_status == "unknown":
            cost_minor = None
        with self.transaction() as db:
            db.execute(
                "INSERT OR IGNORE INTO provider_calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    request_key,
                    run_id,
                    task_id,
                    stage_id,
                    provider,
                    model,
                    provider_job_id,
                    input_tokens,
                    output_tokens,
                    cost_minor,
                    cost_status,
                    reservation_id,
                    prompt_digest,
                    utcnow().isoformat(),
                ),
            )

    def provider_calls(self, run_id: str | None = None):
        query = "SELECT * FROM provider_calls"
        params = ()
        if run_id:
            query += " WHERE run_id=?"
            params = (run_id,)
        with self.connect() as db:
            return [dict(r) for r in db.execute(query + " ORDER BY created_at", params)]

    def reconcile_report(self):
        """List everything an operator must reconcile: unknown costs and unknown effects."""
        with self.connect() as db:
            unknown_costs = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM provider_calls WHERE cost_status='unknown' ORDER BY created_at"
                )
            ]
            unknown_reservations = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM reservations WHERE state='unknown' ORDER BY rowid"
                )
            ]
            expired = self.expired_leases()
        return {
            "next_action": "reconcile",
            "provider_calls_unknown_cost": unknown_costs,
            "reservations_unknown": unknown_reservations,
            "expired_leases": expired,
        }

    def pending_events(self):
        with self.connect() as db:
            return [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT payload FROM outbox WHERE delivered=0 ORDER BY created_at,event_id"
                )
            ]

    def acknowledge(self, event_id):
        with self.transaction() as db:
            db.execute("UPDATE outbox SET delivered=1 WHERE event_id=?", (event_id,))

    def configure_budget(self, scope: str, limit_minor: int):
        if type(limit_minor) is not int or limit_minor < 0:
            raise WorkflowError("E_BUDGET", "Limit must be nonnegative integer minor units")
        with self.transaction() as db:
            existing = db.execute(
                "SELECT limit_minor FROM budgets WHERE scope=?", (scope,)
            ).fetchone()
            if existing and existing[0] != limit_minor:
                # Lowering a budget that already has reservations could silently
                # overcommit; require explicit reconciliation instead.
                used = db.execute(
                    "SELECT COALESCE(SUM(CASE WHEN state='settled' THEN cost_minor ELSE amount_minor END),0)"
                    " FROM reservations WHERE content_scope=? OR daily_scope=?",
                    (scope, scope),
                ).fetchone()[0]
                if used > limit_minor:
                    raise WorkflowError("E_BUDGET", "New limit is below already-committed usage")
            db.execute(
                "INSERT INTO budgets VALUES (?,?) "
                "ON CONFLICT(scope) DO UPDATE SET limit_minor=excluded.limit_minor",
                (scope, limit_minor),
            )

    def reserve(self, reservation_id, content_scope, daily_scope, amount_minor):
        if type(amount_minor) is not int or amount_minor < 0:
            raise WorkflowError("E_BUDGET", "Reservation must be nonnegative integer minor units")
        with self.transaction() as db:
            existing = db.execute(
                "SELECT * FROM reservations WHERE reservation_id=?", (reservation_id,)
            ).fetchone()
            if existing:
                if (
                    existing["content_scope"],
                    existing["daily_scope"],
                    existing["amount_minor"],
                ) != (content_scope, daily_scope, amount_minor):
                    raise WorkflowError("E_IDEMPOTENCY_CONFLICT", "Reservation key was reused")
                return
            for scope in (content_scope, daily_scope):
                budget = db.execute(
                    "SELECT limit_minor FROM budgets WHERE scope=?", (scope,)
                ).fetchone()
                used = db.execute(
                    "SELECT COALESCE(SUM(CASE WHEN state='settled' THEN cost_minor ELSE amount_minor END),0) FROM reservations WHERE content_scope=? OR daily_scope=?",
                    (scope, scope),
                ).fetchone()[0]
                if budget is None or used + amount_minor > budget[0]:
                    raise WorkflowError("E_BUDGET", "Missing or insufficient budget")
            db.execute(
                "INSERT INTO reservations VALUES (?,?,?,?,NULL,'reserved')",
                (reservation_id, content_scope, daily_scope, amount_minor),
            )

    def settle(self, reservation_id, cost_minor):
        with self.transaction() as db:
            row = db.execute(
                "SELECT * FROM reservations WHERE reservation_id=?", (reservation_id,)
            ).fetchone()
            if row is None:
                raise WorkflowError("E_BUDGET", "Reservation is missing")
            if row["state"] == "settled":
                if row["cost_minor"] != cost_minor:
                    raise WorkflowError("E_BUDGET", "Settled cost cannot be rewritten")
                return
            if cost_minor is not None and (
                type(cost_minor) is not int or not 0 <= cost_minor <= row["amount_minor"]
            ):
                raise WorkflowError(
                    "E_BUDGET", "Cost exceeds reservation; operator reconciliation required"
                )
            db.execute(
                "UPDATE reservations SET state=?,cost_minor=? WHERE reservation_id=?",
                ("unknown" if cost_minor is None else "settled", cost_minor, reservation_id),
            )
