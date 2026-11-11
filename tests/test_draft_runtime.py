"""Billing intent, recovery and forward migration regressions (no paid network)."""

import sqlite3
from datetime import timedelta

import pytest

from automatic_work.adapters import StageOutput, build_adapters
from automatic_work.config import FIXTURE, RuntimeConfig, from_env
from automatic_work.contracts import utcnow
from automatic_work.engine import Engine, RunInput
from automatic_work.errors import WorkflowError
from automatic_work.ledger import Ledger
from automatic_work.migrations import BASELINE_SCHEMA
from automatic_work.providers import ChatRequest, ChatResponse, ChatUsage, ProviderCallError


class PaidProvider:
    name = model = "paid-test"
    version = "test"

    def __init__(self, cost=5, status="estimated", error=None):
        self.cost, self.status, self.error = cost, status, error
        self.calls = 0

    def complete(self, req):
        self.calls += 1
        if self.error:
            raise self.error
        return ChatResponse(
            "{}",
            self.name,
            self.model,
            self.version,
            f"job-{self.calls}",
            ChatUsage(100, 50),
            prompt_digest=req.prompt_digest(),
            cost_minor=self.cost,
            cost_status=self.status,
        )


class CallingAdapter:
    def __init__(self, p, swallow=False):
        self.provider, self.swallow = p, swallow

    def execute(self, req, inputs, store, cfg):
        try:
            self.provider.complete(ChatRequest("JSON only", "data", request_key="call-1"))
        except Exception:
            if not self.swallow:
                raise
        return StageOutput(payload=None)


def cfg(**kw):
    defaults = dict(
        environment="draft",
        research_mode="real",
        content_budget_minor=100,
        daily_budget_minor=200,
        tool_max_cost_minor=100,
        llm_prices={"paid-test": {"input": "0", "output": "0"}},
    )
    defaults.update(kw)
    return RuntimeConfig(**defaults).validate()


def paid_engine(tmp_path, p=None, swallow=False, settings=None):
    c = settings or cfg()
    p = p or PaidProvider()
    adapters = build_adapters(c)
    adapters["WF01"] = CallingAdapter(p, swallow)
    e = Engine(tmp_path / "runtime", config=c, adapters=adapters)
    return e, p


def task(e, r, stage="WF01"):
    return next(t for t in e.ledger.snapshot(r)["tasks"] if t["stage_id"] == stage)


def start(e, key="draft", **kw):
    r = e.create_run(RunInput(schedule_key=key, **kw))
    e.advance(r)
    return r, task(e, r)["task_id"]


def test_fixture_default_and_publish_refusal(tmp_path):
    e = Engine(tmp_path / "rt")
    assert e.config.environment == FIXTURE
    assert build_adapters(RuntimeConfig())["WF02"].__class__.__name__ == "UnconfiguredAdapter"


def test_per_call_cost_record_survives_invalid_stage_payload(tmp_path):
    e, p = paid_engine(tmp_path)
    r, t = start(e)
    result = e.execute(t)
    assert result.result_status == "blocked"  # payload intentionally invalid, cost still recorded
    calls = e.ledger.provider_calls(r)
    assert len(calls) == 1 and calls[0]["cost_minor"] == 5
    assert calls[0]["cost_status"] == "estimated"
    assert result.cost.amount_minor == 5 and result.cost_status == "estimated"
    assert calls[0]["prompt_digest"] != ""


@pytest.mark.parametrize("swallow", [False, True])
def test_timeout_unknown_even_when_adapter_swallows_it(tmp_path, swallow):
    e, p = paid_engine(
        tmp_path, PaidProvider(error=ProviderCallError("timeout", timeout=True)), swallow
    )
    r, t = start(e)
    result = e.execute(t)
    assert result.error.code == "E_PROVIDER_UNKNOWN"
    assert result.cost is None and result.cost_status == "unknown"
    assert result.next_action == "reconcile"
    call = e.ledger.provider_calls(r)[0]
    assert call["cost_minor"] is None and call["cost_status"] == "unknown"
    assert e.ledger.reconcile_report()["reservations_unknown"]
    assert p.calls == 1
    e.execute(t)
    assert p.calls == 1


def test_unknown_returned_usage_keeps_reservation(tmp_path):
    e, p = paid_engine(tmp_path, PaidProvider(cost=None, status="unknown"))
    r, t = start(e)
    e.execute(t)
    assert e.ledger.provider_calls(r)[0]["cost_minor"] is None
    assert e.ledger.reconcile_report()["provider_intents_unresolved"]


def test_zero_budget_is_explicit_not_replaced_with_defaults(tmp_path):
    e, p = paid_engine(tmp_path)
    r, t = start(e, content_budget_minor=0, daily_budget_minor=0)
    result = e.execute(t)
    assert result.error.code == "E_BUDGET"
    assert p.calls == 0


def test_api_budget_cannot_raise_operator_cap(tmp_path):
    e, _ = paid_engine(tmp_path)
    with pytest.raises(WorkflowError, match="ceiling"):
        e.create_run(RunInput(schedule_key="raise", daily_budget_minor=201))


def test_actual_overspend_recorded_in_full_and_stops(tmp_path):
    e, p = paid_engine(tmp_path, PaidProvider(cost=150))
    r, t = start(e)
    result = e.execute(t)
    assert result.error.code == "E_BUDGET_OVERRUN"
    assert result.cost.amount_minor == 150
    with e.ledger.connect() as db:
        row = db.execute("SELECT amount_minor,cost_minor FROM reservations").fetchone()
        assert tuple(row) == (10, 150)
    assert e.ledger.provider_calls(r)[0]["cost_minor"] == 150
    assert e.ledger.reconcile_report()["budget_overruns"]


def test_daily_exhaustion_blocks_before_second_call(tmp_path):
    e, p = paid_engine(
        tmp_path,
        PaidProvider(cost=80),
        settings=cfg(call_reservation_minor=100, daily_budget_minor=100),
    )
    _, t = start(e, "a")
    e.execute(t)
    _, t = start(e, "b")
    out = e.execute(t)
    assert out.error.code == "E_BUDGET" and p.calls == 1


def leased(e):
    r, t = start(e)
    req, token = e.ledger.claim(t)
    return r, t, req, token


def expire(e, t):
    with e.ledger.transaction() as db:
        db.execute(
            "UPDATE tasks SET lease_until=? WHERE task_id=?",
            ((utcnow() - timedelta(seconds=1)).isoformat(), t),
        )


def test_open_legacy_reservation_blocks_recovery(tmp_path):
    e, _ = paid_engine(tmp_path)
    r, t, req, _ = leased(e)
    e.ledger.reserve(f"reserve:{t}:1", f"content:{r}", e._daily_scope(), 10)
    expire(e, t)
    assert e.ledger.recover_expired_lease(t)["next_action"] == "reconcile"


def test_crash_after_intent_before_response_never_retries(tmp_path):
    e, _ = paid_engine(tmp_path)
    r, t, req, _ = leased(e)
    e.ledger.begin_provider_call(req, "crash", "digest", 10, "paid-test", "paid-test")
    expire(e, t)
    assert e.ledger.recover_expired_lease(t)["state"] == "blocked"
    assert e.ledger.reconcile_report()["provider_intents_unresolved"]


def test_clean_expired_lease_requeues_with_bounded_attempt(tmp_path):
    e, _ = paid_engine(tmp_path)
    _, t, req, _ = leased(e)
    expire(e, t)
    assert e.ledger.recover_expired_lease(t)["state"] == "ready"
    assert e.ledger.task(t)["request"]["attempt"] == 2


def test_stopped_lease_cannot_be_requeued(tmp_path):
    e, _ = paid_engine(tmp_path)
    r, t, req, _ = leased(e)
    e.ledger.stop(r)
    expire(e, t)
    assert e.ledger.recover_expired_lease(t)["state"] == "cancelled"


def test_saved_response_replayed_without_second_post(tmp_path):
    e, p = paid_engine(tmp_path)
    _, t, req, _ = leased(e)
    meter = e.adapters["WF01"].provider
    chat = ChatRequest("json", "body", request_key="replay")
    with meter.bind(req):
        a = meter.complete(chat)
        b = meter.complete(chat)
    assert a.content == b.content and p.calls == 1
    assert len(e.ledger.provider_calls()) == 1
    expire(e, t)
    assert e.ledger.recover_expired_lease(t)["state"] == "ready"
    newreq, _ = e.ledger.claim(t)
    with meter.bind(newreq):
        meter.complete(chat)
    assert p.calls == 1


def test_request_key_payload_change_is_rejected(tmp_path):
    e, p = paid_engine(tmp_path)
    _, _, req, _ = leased(e)
    meter = e.adapters["WF01"].provider
    with meter.bind(req):
        meter.complete(ChatRequest("json", "body", request_key="same"))
        with pytest.raises(WorkflowError, match="changed"):
            meter.complete(ChatRequest("json", "different", request_key="same"))
    assert p.calls == 1


def test_v020_database_upgrades_losslessly_to_v2(tmp_path):
    path = tmp_path / "old.sqlite3"
    db = sqlite3.connect(path)
    db.executescript(BASELINE_SCHEMA)
    db.execute("INSERT INTO runs VALUES ('r1','k1','fp','{}',0)")
    db.execute("INSERT INTO budgets VALUES ('content:r1',500)")
    db.commit()
    db.close()
    ledger = Ledger(path)
    assert ledger.applied_migrations == [0, 1, 2]
    with ledger.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2
        assert db.execute("SELECT limit_minor FROM budgets").fetchone()[0] == 500
        assert db.execute("SELECT environment FROM runs").fetchone()[0] == "fixture"
    assert Ledger(path).applied_migrations == []


def test_v030_v1_upgrades_with_existing_calls(tmp_path):
    from automatic_work.migrations import MIGRATION_001

    p = tmp_path / "v1.sqlite3"
    db = sqlite3.connect(p)
    db.executescript(BASELINE_SCHEMA + MIGRATION_001)
    db.execute(
        "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY,name TEXT,applied_at TEXT)"
    )
    db.executemany(
        "INSERT INTO schema_migrations VALUES (?,?,?)", [(0, "base", "then"), (1, "draft", "then")]
    )
    db.execute("PRAGMA user_version=1")
    db.commit()
    db.close()
    assert Ledger(p).applied_migrations == [2]


def test_newer_schema_refuses_downgrade(tmp_path):
    p = tmp_path / "future.sqlite3"
    db = sqlite3.connect(p)
    db.execute("PRAGMA user_version=99")
    db.close()
    with pytest.raises(WorkflowError, match="newer"):
        Ledger(p)


@pytest.mark.parametrize(
    "env",
    [
        {"AW_RESEARCH_MODE": "typo"},
        {"AW_LLM_PRICES_JSON": "[]"},
        {"AW_TOOL_MAX_SECONDS": "nan"},
        {"AW_LLM_BASE_URL": "http://unsafe.example/v1"},
    ],
)
def test_invalid_runtime_configuration_fails_closed(env):
    with pytest.raises((ValueError, TypeError)):
        from_env(env)
