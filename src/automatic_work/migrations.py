"""Forward-only SQLite schema migrations for the single-writer ledger.

Version 0 is the v0.2.0 baseline schema created inline by the old Ledger; it is
re-applied with IF NOT EXISTS so an existing ledger file upgrades in place.
Later versions add draft-mode columns and tables. Downgrades are unsupported.
"""

import sqlite3

from .errors import WorkflowError

BASELINE_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, schedule_key TEXT UNIQUE NOT NULL,
    fingerprint TEXT NOT NULL, config TEXT NOT NULL, stopped INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
    stage_id TEXT NOT NULL, state TEXT NOT NULL, request TEXT NOT NULL,
    result TEXT, lease_token TEXT, lease_until TEXT, UNIQUE(run_id, stage_id)
);
CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT NOT NULL, revision INTEGER NOT NULL, task_id TEXT NOT NULL,
    ref TEXT NOT NULL, valid INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(artifact_id,revision), FOREIGN KEY(task_id) REFERENCES tasks(task_id)
);
CREATE TABLE IF NOT EXISTS outbox (
    event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL, task_id TEXT,
    run_id TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS budgets (
    scope TEXT PRIMARY KEY, limit_minor INTEGER NOT NULL CHECK(limit_minor>=0)
);
CREATE TABLE IF NOT EXISTS reservations (
    reservation_id TEXT PRIMARY KEY, content_scope TEXT NOT NULL,
    daily_scope TEXT NOT NULL, amount_minor INTEGER NOT NULL CHECK(amount_minor>=0),
    cost_minor INTEGER, state TEXT NOT NULL
);
"""

MIGRATION_001 = """
ALTER TABLE runs ADD COLUMN environment TEXT NOT NULL DEFAULT 'fixture';
CREATE TABLE IF NOT EXISTS provider_calls (
    request_key TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    stage_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    provider_job_id TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_minor INTEGER,
    cost_status TEXT NOT NULL,
    reservation_id TEXT,
    prompt_digest TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


MIGRATION_002 = """
CREATE TABLE IF NOT EXISTS provider_intents (
    request_key TEXT PRIMARY KEY, task_id TEXT NOT NULL, run_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL, reservation_id TEXT NOT NULL,
    state TEXT NOT NULL, response_ref TEXT, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS provider_intents_task ON provider_intents(task_id);
"""


def _applied_versions(db: sqlite3.Connection) -> set[int]:
    db.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    return {row[0] for row in db.execute("SELECT version FROM schema_migrations")}


def _user_version(db: sqlite3.Connection) -> int:
    return db.execute("PRAGMA user_version").fetchone()[0]


def migrate(db: sqlite3.Connection) -> list[int]:
    """Apply pending migrations in order; returns applied version numbers.

    Statements execute one by one (never executescript) because executescript
    implicitly commits and would break the caller's surrounding transaction.
    """
    from .contracts import utcnow

    versions = _applied_versions(db)
    pragmas = _user_version(db)
    applied = []
    plan = [
        (0, "baseline-0.2.0", BASELINE_SCHEMA),
        (1, "draft-mode-0.3.0", MIGRATION_001),
        (2, "durable-provider-intents-0.3.1", MIGRATION_002),
    ]
    target = max(v for v, _, _ in plan)
    if pragmas > target:
        raise WorkflowError(
            "E_MIGRATION", f"Ledger schema version {pragmas} is newer than this runtime"
        )
    for version, name, script in plan:
        if version in versions:
            continue
        for statement in [s.strip() for s in script.split(";") if s.strip()]:
            db.execute(statement)
        db.execute(
            "INSERT INTO schema_migrations VALUES (?,?,?)",
            (version, name, utcnow().isoformat()),
        )
        db.execute(f"PRAGMA user_version={version}")
        applied.append(version)
    return applied
