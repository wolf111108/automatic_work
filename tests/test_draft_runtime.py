"""Phase 1 tests: draft-mode capability gates, budget loop, migrations."""

import sqlite3

import pytest

from automatic_work.adapters import StageOutput, build_adapters
from automatic_work.config import DRAFT, FIXTURE, RuntimeConfig
from automatic_work.contracts import GenerationRecord, Money, utcnow
from automatic_work.engine import Engine, RunInput
from automatic_work.errors import WorkflowError
from automatic_work.ledger import Ledger
from automatic_work.migrations import BASELINE_SCHEMA


class PaidAdapter:
    """Test adapter performing one billable generation call."""

    def __init__(self, cost_minor=5, unknown=False, fail=False):
        self.cost_minor = cost_minor
        self.unknown = unknown
        self.fail = fail

    def execute(self, request, inputs, store, config):
        if self.fail:
            raise RuntimeError("provider exploded")
        record = GenerationRecord(
            provider="stub",
            model_or_tool="stub-scripted",
            version="1.0.0",
            template_ref=None,
            prompt_ref=None,
            prompt_digest="a" * 64,
            parameters={"usage_input_tokens": 100, "usage_output_tokens": 50},
            seed=None,
            provider_job_id=f"job-{request.task_id[:8]}",
            generated_at=utcnow(),
            input_asset_refs=[],
            usage_cost=None if self.unknown else Money(amount_minor=self.cost_minor),
            cost_status="unknown" if self.unknown else "confirmed",
            terms_ref=request.strategy_ref,
        )
        return StageOutput(
            payload=None,  # never used; these tests stop before artifact assembly
            generations=[record],
        )


def draft_config(**kw):
    return RuntimeConfig(environment=DRAFT, research_mode="real", **kw).validate()


def task_of(engine, run_id, stage):
    return next(t for t in engine.ledger.snapshot(run_id)["tasks"] if t["stage_id"] == stage)


def unlock_wf01(engine, run_id, stage="WF01"):
    engine.execute(task_of(engine, run_id, "WF00")["task_id"])
    return task_of(engine, run_id, stage)["task_id"]


def make_draft_engine(tmp_path, adapter, config=None):
    """Draft engine with the paid adapter injected for paid stages.

    WF00 keeps the offline planner so it succeeds and unlocks downstream tasks,
    exactly like the fixture engine bootstraps a run.
    """
    from automatic_work.adapters import OfflinePlanner

    cfg = config or draft_config()
    adapters = build_adapters(cfg)
    adapters["WF00"] = OfflinePlanner()
    adapters["WF01"] = adapter
    adapters["WF02"] = adapter
    return Engine(tmp_path / "runtime", config=cfg, adapters=adapters)


def test_fixture_mode_refuses_paid_effects_by_default(tmp_path):
    engine = Engine(tmp_path / "rt")  # default fixture config
    assert engine.config.environment == FIXTURE
    assert build_adapters(RuntimeConfig()).__getitem__("WF02").__class__.__name__ == (
        "UnconfiguredAdapter"
    )


def test_draft_mode_rejects_publish_capability(tmp_path):
    from automatic_work.contracts import TaskRequest

    cfg = draft_config()
    engine = Engine(tmp_path / "rt", config=cfg)
    run_id = engine.create_run(RunInput(schedule_key="draft-cap"))
    task = task_of(engine, run_id, "WF01")
    req = TaskRequest.model_validate(task["request"])
    req.allowed_side_effects = ["fetch_public", "publish"]
    # Engine gate must refuse publishing even if a task was forged to request it.
    with pytest.raises(WorkflowError) as exc:
        engine._run_adapter(req)
    assert exc.value.code == "E_CAPABILITY_UNCONFIGURED"


def test_draft_paid_call_reserves_settles_and_records(tmp_path):
    adapter = PaidAdapter(cost_minor=5)
    engine = make_draft_engine(tmp_path, adapter)
    run_id = engine.create_run(
        RunInput(schedule_key="paid-ok", content_budget_minor=100, daily_budget_minor=100)
    )
    task_id = unlock_wf01(engine, run_id)
    engine.execute(task_id)
    # WF01 adapter returns payload None -> contract error blocks after the call,
    # but the budget loop must already have reserved, recorded and settled.
    calls = engine.ledger.provider_calls(run_id)
    assert len(calls) == 1
    assert calls[0]["cost_minor"] == 5
    assert calls[0]["provider"] == "stub"


def test_unknown_cost_never_recorded_as_zero(tmp_path):
    adapter = PaidAdapter(unknown=True)
    engine = make_draft_engine(tmp_path, adapter)
    run_id = engine.create_run(
        RunInput(schedule_key="paid-unknown", content_budget_minor=100, daily_budget_minor=100)
    )
    task_id = unlock_wf01(engine, run_id)
    engine.execute(task_id)
    calls = engine.ledger.provider_calls(run_id)
    assert calls[0]["cost_status"] == "unknown"
    assert calls[0]["cost_minor"] is None
    report = engine.ledger.reconcile_report()
    assert any(r["state"] == "unknown" for r in report["reservations_unknown"])


def test_missing_budget_blocks_paid_task(tmp_path):
    adapter = PaidAdapter(cost_minor=5)
    engine = make_draft_engine(tmp_path, adapter)
    run_id = engine.create_run(RunInput(schedule_key="no-budget"))  # zero budget
    task_id = unlock_wf01(engine, run_id)
    result = engine.execute(task_id)
    assert result.result_status == "blocked"
    assert result.error.code == "E_BUDGET"


def test_budget_exhaustion_blocks_second_run(tmp_path):
    engine = make_draft_engine(tmp_path, PaidAdapter(cost_minor=80))
    run1 = engine.create_run(
        RunInput(schedule_key="a", content_budget_minor=100, daily_budget_minor=100)
    )
    engine.execute(unlock_wf01(engine, run1))  # settles 80 of the 100 daily budget
    run2 = engine.create_run(
        RunInput(schedule_key="b", content_budget_minor=100, daily_budget_minor=100)
    )
    task2 = unlock_wf01(engine, run2)
    result = engine.execute(task2)
    assert result.error.code == "E_BUDGET"


def test_v020_ledger_upgrades_in_place(tmp_path):
    """A ledger file created with the v0.2.0 inline schema upgrades losslessly."""
    path = tmp_path / "old.sqlite3"
    db = sqlite3.connect(path)
    db.executescript(BASELINE_SCHEMA)  # exactly what old Ledger.__init__ ran
    db.execute("INSERT INTO runs VALUES ('r1','k1','fp','{}',0)")
    db.execute("INSERT INTO budgets VALUES ('content:r1', 500)")
    db.commit()
    db.close()

    ledger = Ledger(path)
    assert ledger.applied_migrations == [0, 1]
    with ledger.connect() as db2:
        uv = db2.execute("PRAGMA user_version").fetchone()[0]
        assert uv == 1
        env = db2.execute("SELECT environment FROM runs WHERE run_id='r1'").fetchone()[0]
        assert env == "fixture"
        limit = db2.execute("SELECT limit_minor FROM budgets WHERE scope='content:r1'").fetchone()
        assert limit[0] == 500
        # provider_calls usable
        ledger.record_provider_call(
            request_key="rk1",
            run_id="r1",
            task_id="t1",
            stage_id="WF01",
            provider="stub",
            model="m",
            provider_job_id=None,
            input_tokens=1,
            output_tokens=1,
            cost_minor=None,
            cost_status="unknown",
            reservation_id=None,
            prompt_digest="b" * 64,
        )
    # reopening is idempotent
    again = Ledger(path)
    assert again.applied_migrations == []


def test_newer_schema_refuses_to_downgrade(tmp_path):
    path = tmp_path / "future.sqlite3"
    db = sqlite3.connect(path)
    db.executescript(BASELINE_SCHEMA)
    db.execute("PRAGMA user_version=99")
    db.commit()
    db.close()
    with pytest.raises(WorkflowError) as exc:
        Ledger(path)
    assert exc.value.code == "E_MIGRATION"


def test_expired_lease_recovery_paths(tmp_path):
    engine = make_draft_engine(tmp_path, PaidAdapter())
    run_id = engine.create_run(
        RunInput(schedule_key="lease", content_budget_minor=100, daily_budget_minor=100)
    )
    task_id = unlock_wf01(engine, run_id)
    req, token = engine.ledger.claim(task_id, lease_seconds=-1)
    # unknown provider cost -> recovery must block for reconciliation
    engine.ledger.record_provider_call(
        request_key="rk",
        run_id=run_id,
        task_id=task_id,
        stage_id="WF01",
        provider="stub",
        model="m",
        provider_job_id="j1",
        input_tokens=1,
        output_tokens=1,
        cost_minor=None,
        cost_status="unknown",
        reservation_id=None,
        prompt_digest="c" * 64,
    )
    outcome = engine.ledger.recover_expired_lease(task_id)
    assert outcome["state"] == "blocked"
    # clean task with no unknown cost can be requeued
    task2 = task_of(engine, run_id, "WF02")["task_id"]
    with engine.ledger.transaction() as db:
        db.execute(
            "UPDATE tasks SET state='running',lease_until='2000-01-01T00:00:00+00:00' "
            "WHERE task_id=?",
            (task2,),
        )
    outcome2 = engine.ledger.recover_expired_lease(task2)
    assert outcome2["state"] == "ready"


def test_config_env_loading():

    env = {
        "AW_ENVIRONMENT": "draft",
        "AW_LLM_PROVIDER": "deepseek",
        "AW_CONTENT_BUDGET_MINOR": "500",
        "AW_DAILY_BUDGET_MINOR": "1000",
        "AW_DOMAIN_ALLOWLIST": "Example.com, foo.org",
    }
    from automatic_work.config import from_env

    c = from_env(env)
    assert c.is_draft and c.llm_provider == "deepseek"
    assert c.content_budget_minor == 500
    assert c.domain_allowlist == ["example.com", "foo.org"]
    # fixture default when nothing set
    assert from_env({}).environment == FIXTURE
    # real stage mode without draft environment is rejected
    with pytest.raises(ValueError):
        from_env({"AW_RESEARCH_MODE": "real", "AW_ENVIRONMENT": "fixture"})
