"""End-to-end draft pipeline tests: WF00->WF03 with stub model + mock HTTP.

Covers the acceptance criteria: real-structure input produces a traceable
ResearchBundle, sufficient facts yield VerifiedDossier + ScriptPackage,
missing sources/budget/authority block correctly, restart persistence holds,
and no publishing side effect can ever execute (WF08 stays closed).
"""

import json

from test_research_agent import PAGE_A, fake_guard, transport

from automatic_work.adapters import OfflinePlanner, build_adapters
from automatic_work.config import DRAFT, RuntimeConfig
from automatic_work.engine import Engine, RunInput
from automatic_work.providers import StubChatProvider
from automatic_work.research.fetchers import FetchClient

RESEARCH_DONE = json.dumps(
    {
        "action": "done",
        "candidates": [
            {
                "title": "为什么65%的观众偏爱解说视频",
                "angle": "数据解读",
                "audience_value": "一分钟看懂调研结论",
            }
        ],
        "claims": [
            {
                "text": "2 of 10 respondents chose A, which is 20 percent",
                "kind": "numeric",
                "importance": "core",
                "time_sensitivity": "medium",
                "context": "survey result",
            },
            {
                "text": "The survey was published in November 2026",
                "kind": "event",
                "importance": "supporting",
                "time_sensitivity": "low",
                "context": "publication date",
            },
        ],
    }
)

SCRIPT_GOOD = json.dumps(
    {
        "title_candidates": ["20%的观众选择A", "为什么多数人选A", "数据背后的选择"],
        "selected_title": "20%的观众选择A",
        "premise": "用一组调研数据说明比例与数量的区别",
        "narrative_outline": ["提出问题", "展示数据", "解释结论"],
        "scenes": [
            {
                "scene_id": "S1",
                "order": 1,
                "purpose": "提出问题",
                "target_duration_ms": 8000,
                "narration": "据单一来源截至发稿的调研：如果10个人里2个人选A，那比例是多少？",
                "on_screen_text": ["10人中2人选A"],
                "claim_ids": ["claim-1"],
                "visual_kind": "diagram",
                "visual_brief": "柱状图展示 2/10",
                "music_mood": "轻快",
                "transition_intent": "切入",
                "disclosure_text": "示例数据",
                "source_attribution": "news.example.org",
            },
            {
                "scene_id": "S2",
                "order": 2,
                "purpose": "解释结论",
                "target_duration_ms": 7000,
                "narration": "答案是20%（单一来源，截至发稿），你算对了吗？",
                "on_screen_text": [],
                "claim_ids": ["claim-1"],
                "visual_kind": "diagram",
                "visual_brief": "20% 高亮",
                "music_mood": "轻快",
                "transition_intent": "淡出",
                "disclosure_text": "示例数据",
                "source_attribution": "news.example.org",
            },
        ],
        "narration_full": (
            "据单一来源截至发稿的调研：如果10个人里2个人选A，那比例是多少？"
            "答案是20%（单一来源，截至发稿），你算对了吗？"
        ),
        "glossary": [],
        "publication_draft": {"platform": "douyin", "draft_text": "20%的观众选择A"},
    },
    ensure_ascii=False,
)


def draft_config(**kw):
    return RuntimeConfig(
        environment=DRAFT,
        research_mode="real",
        verification_mode="real",
        script_mode="real",
        **kw,
    ).validate()


def build_engine(tmp_path, table, script=None):
    cfg = draft_config()
    client = FetchClient(cfg, transport=transport(table), guard=fake_guard())
    provider = StubChatProvider(script or [RESEARCH_DONE, SCRIPT_GOOD])
    adapters = build_adapters(cfg, provider=provider)
    adapters["WF00"] = OfflinePlanner()
    from automatic_work.research.agent import ResearchAdapter

    adapters["WF01"] = ResearchAdapter(provider=provider, config=cfg, fetch_client=client)
    return Engine(tmp_path / "runtime", config=cfg, adapters=adapters)


def spec(key, sources, content=100, daily=200):
    return RunInput(
        schedule_key=key,
        objective="draft chain test",
        topic="调研数据解读",
        sources=sources,
        content_budget_minor=content,
        daily_budget_minor=daily,
    )


def test_full_draft_chain_produces_all_artifacts(tmp_path):
    engine = build_engine(tmp_path, {"https://news.example.org/a": PAGE_A})
    outcome = engine.draft(spec("e2e-ok", ["https://news.example.org/a"]))
    by_stage = {s["stage_id"]: s for s in outcome["stages"]}
    assert by_stage["WF00"]["state"] == "succeeded"
    assert by_stage["WF01"]["state"] == "succeeded"
    assert by_stage["WF02"]["state"] == "succeeded"
    assert by_stage["WF03"]["state"] == "succeeded"
    # beyond-scope stages stay unimplemented: blocked, never fabricated success
    assert by_stage["WF04"]["state"] in ("blocked", "ready", "planned")
    assert by_stage["WF04"].get("error") in (None, "E_CAPABILITY_UNCONFIGURED")
    # every model call is traceable: provider, model, cost record
    calls = outcome["provider_calls"]
    assert calls, "paid calls must be recorded"
    assert all(c["provider"] == "stub" for c in calls)


def test_claim_ids_flow_through_all_artifacts(tmp_path):
    engine = build_engine(tmp_path, {"https://news.example.org/a": PAGE_A})
    outcome = engine.draft(spec("e2e-claims", ["https://news.example.org/a"]))
    snapshot = engine.ledger.snapshot(outcome["run_id"])
    artifacts = {}
    for task in snapshot["tasks"]:
        result = task.get("result") or {}
        for ref in result.get("output_refs", []):
            artifacts[task["stage_id"]] = engine.store.load(
                __import__(
                    "automatic_work.contracts", fromlist=["ArtifactRef"]
                ).ArtifactRef.model_validate(ref)
            )
    research = artifacts["WF01"].payload
    dossier = artifacts["WF02"].payload
    script = artifacts["WF03"].payload
    research_ids = {c["claim_id"] for c in research["claims_to_check"]}
    dossier_ids = {c["claim_id"] for c in dossier["claims"]}
    approved = set(dossier["approved_claim_ids"])
    script_used = {cid for scene in script["scenes"] for cid in scene["claim_ids"]}
    assert research_ids & dossier_ids  # traceable chain
    assert script_used <= approved  # script only uses approved claims
    assert script["publication_draft"]["markdown_view_ref"]["sha256"]


def test_missing_sources_block_research(tmp_path):
    engine = build_engine(tmp_path, {"https://news.example.org/gone": b""})
    outcome = engine.draft(spec("e2e-nosrc", ["https://news.example.org/gone"]))
    by_stage = {s["stage_id"]: s for s in outcome["stages"]}
    assert by_stage["WF01"]["state"] == "blocked"
    assert by_stage["WF01"]["error"] == "E_SOURCE_INSUFFICIENT"
    assert by_stage["WF02"]["state"] == "planned"


def test_zero_budget_blocks_paid_stages(tmp_path):
    engine = build_engine(tmp_path, {"https://news.example.org/a": PAGE_A})
    outcome = engine.draft(spec("e2e-nobudget", ["https://news.example.org/a"], content=0, daily=0))
    by_stage = {s["stage_id"]: s for s in outcome["stages"]}
    assert by_stage["WF00"]["state"] == "succeeded"
    assert by_stage["WF01"]["state"] == "blocked"
    assert by_stage["WF01"]["error"] == "E_BUDGET"


def test_restart_preserves_run_artifacts_and_ledger(tmp_path):
    engine = build_engine(tmp_path, {"https://news.example.org/a": PAGE_A})
    outcome = engine.draft(spec("e2e-restart", ["https://news.example.org/a"]))
    run_id = outcome["run_id"]
    data_dir = engine.ledger.path.parent.parent
    # simulate a service restart: same data dir, fresh engine
    restored = build_engine(data_dir.parent, {"https://news.example.org/a": PAGE_A})
    snapshot = restored.ledger.snapshot(run_id)
    assert snapshot["status"] in ("active", "completed", "blocked")
    states = {t["stage_id"]: t["state"] for t in snapshot["tasks"]}
    assert states["WF03"] == "succeeded"
    # artifacts still readable and current
    for task in snapshot["tasks"]:
        result = task.get("result") or {}
        for ref in result.get("output_refs", []):
            from automatic_work.contracts import ArtifactRef

            assert restored.store.load(ArtifactRef.model_validate(ref))
    # provider call ledger persisted
    assert restored.ledger.provider_calls(run_id)


def test_publish_side_effect_never_executable(tmp_path):
    """WF08 publishing stays closed: forged publish authority is refused."""
    from automatic_work.contracts import TaskRequest

    engine = build_engine(tmp_path, {"https://news.example.org/a": PAGE_A})
    outcome = engine.draft(spec("e2e-pub", ["https://news.example.org/a"]))
    wf08 = next(
        t for t in engine.ledger.snapshot(outcome["run_id"])["tasks"] if t["stage_id"] == "WF08"
    )
    req = TaskRequest.model_validate(wf08["request"])
    req.allowed_side_effects = ["publish"]
    import pytest

    from automatic_work.errors import WorkflowError

    with pytest.raises(WorkflowError) as exc:
        engine._run_adapter(req)
    assert exc.value.code == "E_CAPABILITY_UNCONFIGURED"
    assert "publish" in str(exc.value)


def test_duplicate_schedule_key_is_idempotent(tmp_path):
    engine = build_engine(tmp_path, {"https://news.example.org/a": PAGE_A})
    first = engine.draft(spec("e2e-dup", ["https://news.example.org/a"]))
    again = engine.draft(spec("e2e-dup", ["https://news.example.org/a"]))
    assert first["run_id"] == again["run_id"]
    calls = engine.ledger.provider_calls(first["run_id"])
    once = {c["request_key"] for c in calls}
    assert len(once) == len(calls)  # no duplicate billable calls
