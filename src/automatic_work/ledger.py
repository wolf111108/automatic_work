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
                "INSERT INTO runs(run_id,schedule_key,fingerprint,config,environment) VALUES (?,?,?,?,?)",
                (
                    run_id,
                    schedule_key,
                    fingerprint,
                    json.dumps(config),
                    config.get("environment", "fixture"),
                ),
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
            scoped = (
                [t for t in tasks if t["stage_id"] <= "WF03"]
                if run["environment"] == "draft"
                else tasks
            )
            states = {t["state"] for t in scoped}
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
        run = db.execute(
            "SELECT environment,stopped FROM runs WHERE run_id=?", (run_id,)
        ).fetchone()
        if run["stopped"]:
            return
        rows = db.execute("SELECT * FROM tasks WHERE run_id=?", (run_id,)).fetchall()
        by_stage = {r["stage_id"]: r for r in rows}
        for row in rows:
            spec = STAGES[row["stage_id"]]
            if run["environment"] == "draft" and spec.stage_id > "WF03":
                continue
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
        """No replay until all intents/reservations are known and responses durable."""
        with self.transaction() as db:
            row = db.execute(
                "SELECT t.*,r.stopped FROM tasks t JOIN runs r USING(run_id) WHERE task_id=?",
                (task_id,),
            ).fetchone()
            if not row:
                raise WorkflowError("E_NOT_FOUND", "Task does not exist")
            if (
                row["state"] != "running"
                or not row["lease_until"]
                or row["lease_until"] > utcnow().isoformat()
            ):
                raise WorkflowError("E_TASK_STATE", "Only expired running leases can be recovered")
            req = TaskRequest.model_validate_json(row["request"])
            open_calls = db.execute(
                "SELECT COUNT(*) FROM provider_intents WHERE task_id=? "
                "AND (state IN ('inflight','unknown') OR (state='succeeded' AND response_ref IS NULL))",
                (task_id,),
            ).fetchone()[0]
            legacy = db.execute(
                "SELECT COUNT(*) FROM provider_calls c LEFT JOIN provider_intents i "
                "USING(request_key) WHERE c.task_id=? AND i.request_key IS NULL",
                (task_id,),
            ).fetchone()[0]
            unknown = db.execute(
                "SELECT COUNT(*) FROM provider_calls WHERE task_id=? AND cost_status='unknown'",
                (task_id,),
            ).fetchone()[0]
            open_reservations = db.execute(
                "SELECT COUNT(*) FROM reservations WHERE state != 'settled' AND "
                "(reservation_id LIKE ? OR reservation_id IN "
                "(SELECT reservation_id FROM provider_intents WHERE task_id=?))",
                (f"reserve:{task_id}:%", task_id),
            ).fetchone()[0]
            if legacy or open_calls or unknown or open_reservations:
                state, action = "blocked", "reconcile"
            elif row["stopped"] or utcnow() >= req.deadline_at or req.attempt >= req.max_attempts:
                state, action = "cancelled", "stop"
            else:
                state, action = "ready", "retry"
                req.attempt += 1
            db.execute(
                "UPDATE tasks SET state=?,request=?,lease_token=NULL,lease_until=NULL WHERE task_id=?",
                (state, req.model_dump_json(), task_id),
            )
            self.event(
                db, "task.lease_recovered", req.run_id, task_id, to_state=state, next_action=action
            )
            return {"task_id": task_id, "state": state, "next_action": action}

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
            intents = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM provider_intents WHERE state IN ('inflight','unknown')"
                )
            ]
            open_reservations = [
                dict(r) for r in db.execute("SELECT * FROM reservations WHERE state='reserved'")
            ]
            overruns = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM reservations WHERE state='settled' AND cost_minor>amount_minor"
                )
            ]
            expired = self.expired_leases()
        return {
            "next_action": "reconcile",
            "provider_calls_unknown_cost": unknown_costs,
            "reservations_unknown": unknown_reservations,
            "expired_leases": expired,
            "provider_intents_unresolved": intents,
            "reservations_open": open_reservations,
            "budget_overruns": overruns,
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
        with self.transaction() as db:
            self._reserve_tx(db, reservation_id, content_scope, daily_scope, amount_minor)

    def _reserve_tx(self, db, reservation_id, content_scope, daily_scope, amount_minor):
        if type(amount_minor) is not int or amount_minor < 0:
            raise WorkflowError("E_BUDGET", "Reservation must be a nonnegative integer")
        existing = db.execute(
            "SELECT * FROM reservations WHERE reservation_id=?", (reservation_id,)
        ).fetchone()
        if existing:
            if (existing["content_scope"], existing["daily_scope"], existing["amount_minor"]) != (
                content_scope,
                daily_scope,
                amount_minor,
            ):
                raise WorkflowError("E_IDEMPOTENCY_CONFLICT", "Reservation key was reused")
            return
        for scope in (content_scope, daily_scope):
            budget = db.execute(
                "SELECT limit_minor FROM budgets WHERE scope=?", (scope,)
            ).fetchone()
            used = db.execute(
                "SELECT COALESCE(SUM(CASE WHEN state='settled' THEN cost_minor ELSE amount_minor END),0) "
                "FROM reservations WHERE content_scope=? OR daily_scope=?",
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

    def begin_provider_call(
        self, req, key, fingerprint, amount_minor, provider, model, prompt_digest=""
    ):
        """Register request intent and reserve its maximum before any outbound POST."""
        with self.transaction() as db:
            prior = db.execute(
                "SELECT * FROM provider_intents WHERE request_key=?", (key,)
            ).fetchone()
            if prior:
                if prior["fingerprint"] != fingerprint or prior["task_id"] != req.task_id:
                    raise WorkflowError("E_IDEMPOTENCY_CONFLICT", "Provider request key changed")
                if prior["state"] == "succeeded" and prior["response_ref"]:
                    return json.loads(prior["response_ref"])
                raise WorkflowError("E_RECONCILE", "Existing provider request must not be replayed")
            row = db.execute(
                "SELECT t.state,t.request,t.lease_until,r.stopped FROM tasks t JOIN runs r USING(run_id) WHERE task_id=?",
                (req.task_id,),
            ).fetchone()
            if (
                not row
                or row["stopped"]
                or row["state"] != "running"
                or not row["lease_until"]
                or row["lease_until"] <= utcnow().isoformat()
                or json.loads(row["request"])["attempt"] != req.attempt
                or utcnow() >= req.deadline_at
            ):
                raise WorkflowError("E_STOPPED", "Task is not authorized to start another call")
            # Unknown legacy calls block as well, even if an older client released their reservation.
            if db.execute(
                "SELECT 1 FROM provider_calls WHERE run_id=? AND cost_status='unknown' LIMIT 1",
                (req.run_id,),
            ).fetchone():
                raise WorkflowError("E_RECONCILE", "Run has unresolved provider costs")
            rid = f"call:{key}"
            daily = f"daily:{utcnow().date().isoformat()}"
            run_config = json.loads(
                db.execute("SELECT config FROM runs WHERE run_id=?", (req.run_id,)).fetchone()[0]
            )
            runtime = run_config.get("runtime", {})
            call_count = db.execute(
                "SELECT COUNT(*) FROM provider_intents WHERE task_id=?", (req.task_id,)
            ).fetchone()[0]
            if call_count >= runtime.get("tool_max_calls", 0):
                raise WorkflowError("E_CALL_LIMIT", "Model call count limit reached")
            task_spent = db.execute(
                "SELECT COALESCE(SUM(CASE WHEN r.state='settled' THEN r.cost_minor "
                "ELSE r.amount_minor END),0) FROM reservations r "
                "JOIN provider_intents i USING(reservation_id) WHERE i.task_id=?",
                (req.task_id,),
            ).fetchone()[0]
            if task_spent + amount_minor > min(
                req.max_cost.amount_minor, runtime.get("tool_max_cost_minor", 0)
            ):
                raise WorkflowError("E_BUDGET", "Task call budget is exhausted")
            # At a UTC day boundary retain the frozen, operator-authorized daily cap.
            db.execute(
                "INSERT OR IGNORE INTO budgets VALUES (?,?)",
                (daily, run_config.get("daily_budget_minor", 0)),
            )
            self._reserve_tx(db, rid, f"content:{req.run_id}", daily, amount_minor)
            now = utcnow().isoformat()
            db.execute(
                "INSERT INTO provider_intents VALUES (?,?,?,?,?,'inflight',NULL,?,?)",
                (key, req.task_id, req.run_id, fingerprint, rid, now, now),
            )
            db.execute(
                "INSERT INTO provider_calls VALUES (?,?,?,?,?,?,NULL,0,0,NULL,'unknown',?,?,?)",
                (
                    key,
                    req.run_id,
                    req.task_id,
                    req.stage_id,
                    provider,
                    model,
                    rid,
                    prompt_digest or fingerprint,
                    now,
                ),
            )
            self.event(
                db,
                "provider.intent",
                req.run_id,
                req.task_id,
                request_key=key,
                reservation_id=rid,
                reserved_minor=amount_minor,
            )
            return None

    def finish_provider_call(self, key, response=None, response_ref=None, rejected=False):
        """Commit actual cost and result. Never clip an overrun or discard unknown state."""
        with self.transaction() as db:
            intent = db.execute(
                "SELECT * FROM provider_intents WHERE request_key=?", (key,)
            ).fetchone()
            if not intent or intent["state"] != "inflight":
                raise WorkflowError("E_CALL_STATE", "Only an inflight intent can be finalized")
            status = "confirmed" if rejected else (response.cost_status if response else "unknown")
            cost = (
                0
                if rejected
                else (response.cost_minor if response and status != "unknown" else None)
            )
            if cost is not None and (type(cost) is not int or cost < 0):
                cost, status = None, "unknown"
            state = "rejected" if rejected else "unknown" if status == "unknown" else "succeeded"
            rid = intent["reservation_id"]
            reserved = db.execute(
                "SELECT amount_minor FROM reservations WHERE reservation_id=?", (rid,)
            ).fetchone()[0]
            db.execute(
                "UPDATE reservations SET state=?,cost_minor=? WHERE reservation_id=?",
                ("unknown" if status == "unknown" else "settled", cost, rid),
            )
            db.execute(
                "UPDATE provider_intents SET state=?,response_ref=?,updated_at=? WHERE request_key=?",
                (
                    state,
                    json.dumps(response_ref) if response_ref else None,
                    utcnow().isoformat(),
                    key,
                ),
            )
            db.execute(
                "UPDATE provider_calls SET provider_job_id=?,input_tokens=?,output_tokens=?,"
                "cost_minor=?,cost_status=? WHERE request_key=?",
                (
                    response.provider_job_id if response else None,
                    response.usage.input_tokens if response else 0,
                    response.usage.output_tokens if response else 0,
                    cost,
                    status,
                    key,
                ),
            )
            self.event(
                db,
                "provider.finished",
                intent["run_id"],
                intent["task_id"],
                request_key=key,
                state=state,
                cost_minor=cost,
                cost_status=status,
            )
            overrun = cost is not None and cost > reserved
            if overrun:
                self.event(
                    db,
                    "budget.overrun",
                    intent["run_id"],
                    intent["task_id"],
                    request_key=key,
                    actual_minor=cost,
                    reserved_minor=reserved,
                )
        # Raise after commit: preserve the real liability, including an overspend.
        if overrun:
            raise WorkflowError("E_BUDGET_OVERRUN", "Actual cost exceeds reservation; reconcile")

    def task_cost(self, task_id):
        with self.connect() as db:
            calls = [
                dict(r)
                for r in db.execute("SELECT * FROM provider_calls WHERE task_id=?", (task_id,))
            ]
            open_intents = db.execute(
                "SELECT COUNT(*) FROM provider_intents WHERE task_id=? "
                "AND state IN ('inflight','unknown')",
                (task_id,),
            ).fetchone()[0]
            overruns = db.execute(
                "SELECT COUNT(*) FROM provider_calls c JOIN reservations r "
                "ON c.reservation_id=r.reservation_id WHERE c.task_id=? "
                "AND r.cost_minor>r.amount_minor",
                (task_id,),
            ).fetchone()[0]
        unknown = bool(open_intents) or any(c["cost_status"] == "unknown" for c in calls)
        status = (
            "unknown"
            if unknown
            else "estimated"
            if any(c["cost_status"] == "estimated" for c in calls)
            else "confirmed"
        )
        total = None if unknown else sum(c["cost_minor"] or 0 for c in calls)
        return total, status, calls, bool(overruns)
