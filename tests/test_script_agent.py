"""WF03 Script Agent tests: deterministic validation of model output."""

import json
from datetime import timedelta

from automatic_work.config import DRAFT, RuntimeConfig
from automatic_work.contracts import utcnow
from automatic_work.payloads import ScriptPackage
from automatic_work.providers import StubChatProvider
from automatic_work.scripting.agent import ScriptAdapter
from automatic_work.scripting.markdown import render_markdown


def draft_cfg():
    return RuntimeConfig(environment=DRAFT, script_mode="real").validate()


def make_dossier(approved_ids, claims):
    return {
        "research_ref": _ref("ResearchBundle", "r"),
        "brief_ref": _ref("RunBrief", "b"),
        "claims": claims,
        "sources": [],
        "approved_claim_ids": approved_ids,
        "excluded_claim_ids": [],
        "central_thesis": "thesis",
        "risk_level": "low",
        "valid_until": (utcnow() + timedelta(days=30)).isoformat(),
        "recheck_triggers": [],
        "review_checks": [],
    }


def _ref(artifact_type, prefix):
    return {
        "artifact_id": f"{prefix}-0001",
        "artifact_type": artifact_type,
        "revision": 1,
        "schema_version": "1.0.0",
        "uri": f"object://sha256/{'a' * 64}",
        "sha256": "a" * 64,
    }


def claim(cid, status="verified", qualifiers=None, wording=None):
    return {
        "claim_id": cid,
        "parent_claim_id": None,
        "statement": f"statement of {cid}",
        "kind": "numeric",
        "status": status,
        "support_source_ids": ["s1"],
        "contradict_source_ids": [],
        "origin_groups": ["origin-a", "origin-b"],
        "verdict_reason": "test",
        "allowed_wording": wording,
        "mandatory_qualifiers": qualifiers or [],
        "usage": "assert",
        "calculation_ref": None,
        "checked_at": utcnow().isoformat(),
        "valid_until": (utcnow() + timedelta(days=30)).isoformat(),
        "reviewer": "test",
        "single_source_exception": None,
    }


def good_script(claim_ids=("c1",), qualifiers=None):
    qualifier_text = "".join(qualifiers or [])
    narration = f"开场白，介绍{qualifier_text}核心事实。"
    return {
        "title_candidates": ["标题一", "标题二"],
        "selected_title": "标题一",
        "premise": "解释核心事实",
        "narrative_outline": ["引入", "展开", "收尾"],
        "scenes": [
            {
                "scene_id": "S1",
                "order": 1,
                "purpose": "引入",
                "target_duration_ms": 8000,
                "narration": narration,
                "on_screen_text": ["开场"],
                "claim_ids": list(claim_ids),
                "visual_kind": "diagram",
                "visual_brief": "示意图",
                "music_mood": "平静",
                "transition_intent": "切入",
                "disclosure_text": "",
                "source_attribution": "",
            },
            {
                "scene_id": "S2",
                "order": 2,
                "purpose": "收尾",
                "target_duration_ms": 6000,
                "narration": "收尾总结。",
                "on_screen_text": [],
                "claim_ids": [],
                "visual_kind": "original_capture",
                "visual_brief": "结尾画面",
                "music_mood": "平静",
                "transition_intent": "淡出",
                "disclosure_text": "",
                "source_attribution": "",
            },
        ],
        "narration_full": narration + "收尾总结。",
        "glossary": [],
        "publication_draft": {"platform": "douyin", "draft_text": "..."},
    }


class FakeEnvelope:
    def __init__(self, payload):
        self.payload = payload
        self.stage_id = "WF02"


class FakeReq:
    task_id = "t-script"

    def __init__(self, refs):
        self.input_refs = refs


def run_script(tmp_path, dossier_payload, script_responses, provider=None):
    from automatic_work.storage import ObjectStore

    store = ObjectStore(tmp_path / "objects")
    provider = provider or StubChatProvider(
        [json.dumps(response, ensure_ascii=False) for response in script_responses]
    )
    adapter = ScriptAdapter(provider=provider, config=draft_cfg())
    req = FakeReq(
        [
            _ArtifactRefShim(_ref("RunBrief", "b")),
            _ArtifactRefShim(_ref("VerifiedDossier", "d")),
        ]
    )
    out = adapter.execute(
        request=req, inputs={"WF02": FakeEnvelope(dossier_payload)}, store=store, config={}
    )
    if out.payload is not None:
        ScriptPackage.model_validate(out.payload)
    return out, store


class _ArtifactRefShim:
    def __init__(self, raw):
        from automatic_work.contracts import ArtifactRef

        self._ref = ArtifactRef.model_validate(raw)

    def model_dump(self, mode="json"):
        return self._ref.model_dump(mode=mode)


def test_valid_script_produces_package_and_markdown(tmp_path):
    dossier = make_dossier(["c1"], [claim("c1")])
    out, store = run_script(tmp_path, dossier, [good_script()])
    assert out.error is None
    assert out.payload["selected_title"] == "标题一"
    assert out.payload["total_target_duration_ms"] == 14000
    markdown_ref = out.payload["publication_draft"]["markdown_view_ref"]
    assert markdown_ref["media_type"] == "text/markdown"
    # markdown is derived from the same payload version
    text = render_markdown(out.payload)
    assert "标题一" in text and "S1" in text


def test_new_claim_ids_rejected(tmp_path):
    """New facts must return to WF02, never enter the script (E_NEW_CLAIM rule)."""
    dossier = make_dossier(["c1"], [claim("c1")])
    bad = good_script()
    bad["scenes"][0]["claim_ids"] = ["c1", "c9-new-fact"]
    repair = good_script()
    out, _ = run_script(tmp_path, dossier, [bad, repair])
    # first attempt rejected; repair round succeeds with same provider budget
    assert out.error is None
    assert all("c9-new-fact" not in s["claim_ids"] for s in out.payload["scenes"])


def test_new_claim_persists_after_repairs_blocks(tmp_path):
    dossier = make_dossier(["c1"], [claim("c1")])
    bad = good_script()
    bad["scenes"][0]["claim_ids"] = ["c9"]
    out, _ = run_script(tmp_path, dossier, [bad, bad, bad])  # initial + 2 repairs
    assert out.error is not None
    assert "unapproved claim ids" in out.error.message
    assert out.error.code == "E_HARD_CHECK"


def test_missing_qualifier_rejected_then_repaired(tmp_path):
    """T06: dropping a qualified claim's qualifier fails validation."""
    dossier = make_dossier(["c1"], [claim("c1", status="qualified", qualifiers=["据官方统计"])])
    bad = good_script()  # narration lacks the qualifier
    good = good_script(qualifiers=["据官方统计"])
    out, _ = run_script(tmp_path, dossier, [bad, good])
    assert out.error is None
    assert "据官方统计" in out.payload["scenes"][0]["narration"]
    assert out.payload["fact_coverage"][0]["qualifiers_present"] == ["据官方统计"]


def test_qualifier_missing_after_repairs_blocks(tmp_path):
    dossier = make_dossier(["c1"], [claim("c1", status="qualified", qualifiers=["据官方统计"])])
    bad = good_script()
    out, _ = run_script(tmp_path, dossier, [bad, bad, bad])
    assert out.error is not None
    assert "qualifier" in out.error.message


def test_narration_mismatch_rejected(tmp_path):
    dossier = make_dossier(["c1"], [claim("c1")])
    bad = good_script()
    bad["narration_full"] = "完全不同的旁白。"
    out, _ = run_script(tmp_path, dossier, [bad, bad, bad])
    assert out.error is not None
    assert "narration_full" in out.error.message


def test_invalid_json_keeps_retrying_within_budget(tmp_path):
    dossier = make_dossier(["c1"], [claim("c1")])
    out, _ = run_script(tmp_path, dossier, [good_script()])
    # provider script always returns the valid one; simulate malformed JSON:
    from automatic_work.providers import StubChatProvider
    from automatic_work.scripting.agent import ScriptAdapter
    from automatic_work.storage import ObjectStore

    store = ObjectStore(tmp_path / "objects2")
    adapter = ScriptAdapter(
        provider=StubChatProvider(["not json", "still not json", "{broken"]), config=draft_cfg()
    )
    out2 = adapter.execute(
        request=FakeReq([]), inputs={"WF02": FakeEnvelope(dossier)}, store=store, config={}
    )
    assert out2.error is not None


def test_missing_provider_blocks(tmp_path):
    from automatic_work.scripting.agent import ScriptAdapter
    from automatic_work.storage import ObjectStore

    store = ObjectStore(tmp_path / "objects3")
    adapter = ScriptAdapter(provider=None, config=draft_cfg())
    dossier = make_dossier(["c1"], [claim("c1")])
    out = adapter.execute(
        request=FakeReq([]), inputs={"WF02": FakeEnvelope(dossier)}, store=store, config={}
    )
    assert out.error.code == "E_CAPABILITY_UNCONFIGURED"
