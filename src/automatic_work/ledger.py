"""Single-node SQLite control plane. All timestamps are UTC RFC3339."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from .contracts import STAGES, run_spec, utc_now, ContractError

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS runs (
 run_id TEXT PRIMARY KEY, content_id TEXT NOT NULL UNIQUE, request_key TEXT NOT NULL UNIQUE,
 status TEXT NOT NULL, spec_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
 task_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
 stage_id TEXT NOT NULL, status TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0,
 result_json TEXT, UNIQUE(run_id, stage_id)
);
CREATE TABLE IF NOT EXISTS artifacts (
 artifact_id TEXT NOT NULL, revision INTEGER NOT NULL, task_id TEXT NOT NULL REFERENCES tasks(task_id),
 artifact_type TEXT NOT NULL, uri TEXT NOT NULL, sha256 TEXT NOT NULL,
 PRIMARY KEY(artifact_id, revision)
);
CREATE TABLE IF NOT EXISTS outbox (
 event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL, run_id TEXT NOT NULL,
 task_id TEXT NOT NULL, payload_json TEXT NOT NULL, occurred_at TEXT NOT NULL,
 delivered_at TEXT
);
CREATE TABLE IF NOT EXISTS audit (
 id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, old_status TEXT,
 new_status TEXT NOT NULL, reason TEXT NOT NULL, occurred_at TEXT NOT NULL
);
"""

def _json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def new_id() -> str:
    return str(uuid.uuid4())

class Ledger:
    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "ledger.sqlite3"
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def create_run(self, spec: dict[str, Any], request_key: str) -> tuple[str, bool]:
        run_spec(spec)
        if not isinstance(request_key, str) or not request_key.strip():
            raise ContractError("request_key must be nonempty")
        serialized = _json(spec)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT run_id, spec_json FROM runs WHERE request_key=?", (request_key,)).fetchone()
            if prior:
                if prior["spec_json"] != serialized:
                    raise ContractError("idempotency key already used with different run spec")
                return prior["run_id"], False
            run_id, content_id = new_id(), new_id()
            db.execute("INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?)", (run_id, content_id, request_key, "created", serialized, utc_now()))
            for stage in STAGES:
                db.execute("INSERT INTO tasks (task_id, run_id, stage_id, status) VALUES (?, ?, ?, ?)", (new_id(), run_id, stage, "planned"))
            return run_id, True

    def inspect_run(self, run_id: str) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                raise ContractError("run not found")
            result = dict(row)
            result["spec"] = json.loads(result.pop("spec_json"))
            result["tasks"] = [dict(r) for r in db.execute("SELECT task_id,stage_id,status,attempt,result_json FROM tasks WHERE run_id=? ORDER BY stage_id", (run_id,))]
            for task in result["tasks"]:
                raw = task.pop("result_json")
                task["result"] = json.loads(raw) if raw else None
            return result

    def block_unimplemented(self, run_id: str, stage: str) -> dict[str, Any]:
        if stage not in STAGES:
            raise ContractError("unknown stage")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM tasks WHERE run_id=? AND stage_id=?", (run_id, stage)).fetchone()
            if row is None:
                raise ContractError("task not found")
            if row["status"] == "blocked":
                return json.loads(row["result_json"])
            if row["status"] != "planned":
                raise ContractError("task cannot be started from current state")
            # No stage handler is registered yet. Even WF08 dry_run is blocked until
            # its full input and quality validators exist; no success is fabricated.
            result = {"task_id": row["task_id"], "run_id": run_id, "stage_id": stage,
                      "attempt": 1, "result_status": "blocked", "output_refs": [], "checks": [],
                      "cost": None, "cost_status": "unknown", "side_effects": [],
                      "error": {"code": "E_NOT_IMPLEMENTED", "category": "capability", "retryable": False,
                                "message": "Stage handler and domain validators are not implemented", "evidence_ref": None},
                      "next_action": "await_capability", "completed_at": utc_now()}
            db.execute("UPDATE tasks SET status=?, attempt=?, result_json=? WHERE task_id=?", ("blocked", 1, _json(result), row["task_id"]))
            db.execute("UPDATE runs SET status='blocked' WHERE run_id=?", (run_id,))
            db.execute("INSERT INTO audit(task_id,old_status,new_status,reason,occurred_at) VALUES (?,?,?,?,?)", (row["task_id"], "planned", "blocked", "E_NOT_IMPLEMENTED", utc_now()))
            return result
