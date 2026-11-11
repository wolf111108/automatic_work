"""Default-composition end-to-end draft tests with external transports mocked."""

import json
from dataclasses import replace

import pytest
from draft_helpers import config, engine, research_reply, script, spec

from automatic_work.contracts import ArtifactRef, TaskRequest
from automatic_work.engine import RunInput
from automatic_work.errors import WorkflowError
from automatic_work.providers import StubChatProvider


def artifacts(e, run_id):
    return {
        task["stage_id"]: e.store.load(ArtifactRef.model_validate(task["result"]["output_refs"][0]))
        for task in e.ledger.snapshot(run_id)["tasks"]
        if task["result"] and task["result"]["output_refs"]
    }


def test_full_draft_chain_produces_all_artifacts(tmp_path, monkeypatch):
    e = engine(tmp_path, monkeypatch)
    result = e.draft(spec())
    states = {s["stage_id"]: s["state"] for s in result["stages"]}
    assert [states[f"WF0{i}"] for i in range(4)] == ["succeeded"] * 4, result
    assert result["status"] == "completed"
    assert all(states[f"WF{i:02}"] == "planned" for i in range(4, 12))
    assert len(result["provider_calls"]) == 2


def test_claims_and_typed_artifact_references_flow_through_chain(tmp_path, monkeypatch):
    e = engine(tmp_path, monkeypatch)
    run = e.draft(spec())
    a = artifacts(e, run["run_id"])
    dossier, screenplay = a["WF02"].payload, a["WF03"].payload
    assert dossier["research_ref"]["artifact_id"] == a["WF01"].artifact_id
    assert dossier["brief_ref"]["artifact_id"] == a["WF00"].artifact_id
    assert screenplay["dossier_ref"]["artifact_id"] == a["WF02"].artifact_id
    assert screenplay["scenes"][0]["claim_ids"] == dossier["approved_claim_ids"]
    for c in dossier["claims"]:
        for evidence in c["evidence"]:
            ref = evidence["text_ref"]
            text = e.store.read(ref["uri"], ref["sha256"]).decode()
            assert text[evidence["start"] : evidence["end"]] == c["statement"]


def test_missing_sources_block_research(tmp_path, monkeypatch):
    e = engine(tmp_path, monkeypatch)
    outcome = e.draft(
        RunInput(schedule_key="missing", topic="调研", sources=["https://news.example.org/missing"])
    )
    assert outcome["stages"][1]["error"] == "E_SOURCE_INSUFFICIENT"
    assert not outcome["provider_calls"]


class PaidScripted(StubChatProvider):
    name, model, version = "paid-test", "paid-test", "test-v1"

    def complete(self, request):
        response = super().complete(request)
        return replace(
            response,
            provider=self.name,
            model_or_tool=self.model,
            cost_minor=5,
            cost_status="estimated",
        )


def paid_config(**kw):
    return config(llm_prices={"paid-test": {"input": "0", "output": "0"}}, **kw)


def test_positive_cost_allows_next_stage_and_is_not_promoted_to_confirmed(tmp_path, monkeypatch):
    p = PaidScripted([research_reply(), json.dumps(script(cid="claim-1"), ensure_ascii=False)])
    e = engine(tmp_path, monkeypatch, provider=p, cfg=paid_config())
    outcome = e.draft(spec())
    assert outcome["status"] == "completed", outcome
    assert sum(c["cost_minor"] for c in outcome["provider_calls"]) == 10
    with e.ledger.connect() as db:
        assert db.execute("SELECT sum(cost_minor) FROM reservations").fetchone()[0] == 10
    assert artifacts(e, outcome["run_id"])["WF03"]
    tasks = e.ledger.snapshot(outcome["run_id"])["tasks"]
    assert tasks[3]["result"]["cost_status"] == "estimated"
    assert tasks[3]["result"]["cost"]["amount_minor"] == 5


def test_zero_authorization_blocks_before_paid_model(tmp_path, monkeypatch):
    p = PaidScripted([research_reply()])
    e = engine(tmp_path, monkeypatch, provider=p, cfg=paid_config())
    outcome = e.draft(spec(content_budget_minor=0, daily_budget_minor=0))
    assert outcome["stages"][1]["error"] == "E_BUDGET"
    assert p._cursor == 0
    assert not outcome["provider_calls"]


def test_restart_preserves_artifacts_and_provider_audit(tmp_path, monkeypatch):
    e = engine(tmp_path, monkeypatch)
    outcome = e.draft(spec())
    restored = engine(tmp_path, monkeypatch)
    assert restored.ledger.snapshot(outcome["run_id"])["status"] == "completed"
    assert len(artifacts(restored, outcome["run_id"])) == 4
    assert len(restored.ledger.provider_calls(outcome["run_id"])) == 2


def test_publish_is_not_grantable(tmp_path, monkeypatch):
    e = engine(tmp_path, monkeypatch)
    r = e.create_run(spec())
    req = TaskRequest.model_validate(e.ledger.snapshot(r)["tasks"][8]["request"])
    req.allowed_side_effects = ["publish"]
    with pytest.raises(WorkflowError, match="Unauthorized"):
        e._run_adapter(req)


def test_duplicate_schedule_key_never_calls_provider_twice(tmp_path, monkeypatch):
    p = StubChatProvider([research_reply(), json.dumps(script(cid="claim-1"), ensure_ascii=False)])
    e = engine(tmp_path, monkeypatch, provider=p)
    a = e.draft(spec())
    b = e.draft(spec())
    assert a["run_id"] == b["run_id"]
    assert p._cursor == 2
    assert a["provider_calls"] == b["provider_calls"]


def test_runtime_change_does_not_silently_resume_old_run(tmp_path, monkeypatch):
    e = engine(tmp_path, monkeypatch)
    r = e.create_run(spec())
    changed = engine(tmp_path, monkeypatch, cfg=config(tool_max_calls=7))
    state = changed.advance(r)
    assert state["tasks"][0]["result"]["error"]["code"] == "E_RUNTIME_CONFIG"


def test_incorrect_ratio_never_reaches_script(tmp_path, monkeypatch):
    from automatic_work.research.fetchers import FetchClient

    wrong = "100个样本中20个通过，通过率90%。"
    p = StubChatProvider([research_reply(wrong)])
    e = engine(tmp_path, monkeypatch, provider=p)
    monkeypatch.setattr(
        FetchClient,
        "_default_transport",
        lambda self, url, timeout: (200, {"content-type": "text/html"}, f"<p>{wrong}</p>".encode()),
    )
    outcome = e.draft(spec())
    assert outcome["stages"][2]["error"] == "E_CORE_CLAIM_UNRESOLVED"
    assert outcome["stages"][3]["state"] == "planned"
