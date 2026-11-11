"""Bound visible text in every channel; legitimate IDs do not authorize invented facts."""

import copy
import json
from datetime import timedelta

import pytest
from draft_helpers import script, scripting_inputs

from automatic_work.contracts import utcnow
from automatic_work.providers import StubChatProvider
from automatic_work.scripting.agent import ScriptAdapter
from automatic_work.storage import ObjectStore


def run(tmp_path, drafts, mutate_inputs=None):
    store = ObjectStore(tmp_path / "objects")
    req, inputs = scripting_inputs(store)
    if mutate_inputs:
        mutate_inputs(req, inputs)
    provider = StubChatProvider(
        [json.dumps(d, ensure_ascii=False) if not isinstance(d, str) else d for d in drafts]
    )
    return ScriptAdapter(provider=provider).execute(req, inputs, store, {}), store, provider


def test_valid_script_produces_package_markdown_and_asset_requests(tmp_path):
    out, store, _ = run(tmp_path, [script()])
    assert out.error is None
    ref = out.payload["publication_draft"]["markdown_view_ref"]
    text = store.read(ref["uri"], ref["sha256"]).decode()
    assert text.startswith("# 资料解读\n")  # actual Markdown bytes, not a JSON string wrapper
    assert out.payload["asset_requests"]
    assert out.payload["dossier_ref"]["artifact_type"] == "VerifiedDossier"
    assert out.payload["fact_coverage"][0]["qualifiers_present"]


def test_invalid_claim_id_can_be_repaired(tmp_path):
    bad = script(cid="invented")
    out, _, provider = run(tmp_path, [bad, script()])
    assert out.error is None
    assert provider._cursor == 2


def test_unapproved_claim_ids_exhaust_repairs(tmp_path):
    out, _, provider = run(tmp_path, [script(cid="invented")])
    assert out.error.code == "E_HARD_CHECK"
    assert provider._cursor == 3


@pytest.mark.parametrize(
    "channel", ["narration", "on_screen_text", "title", "publication", "premise", "outline"]
)
def test_new_fact_with_valid_claim_id_is_rejected(tmp_path, channel):
    bad = script()
    fake = "产品性能提高999倍，效果得到全面证明。"
    if channel == "narration":
        bad["scenes"][0]["narration"] += fake
        bad["narration_full"] += fake
    elif channel == "on_screen_text":
        bad["scenes"][0]["on_screen_text"] = [fake]
    elif channel == "title":
        bad["title_candidates"] = [fake]
        bad["selected_title"] = fake
    elif channel == "publication":
        bad["publication_draft"]["description"] = fake
    elif channel == "premise":
        bad["premise"] = fake
    else:
        bad["narrative_outline"] = [fake]
    out, *_ = run(tmp_path, [bad])
    assert out.error.code == "E_HARD_CHECK"


def test_missing_claim_ids_cannot_hide_factual_narration(tmp_path):
    bad = script()
    bad["scenes"][0]["claim_ids"] = []
    out, *_ = run(tmp_path, [bad])
    assert out.error


def test_dropped_qualifier_rejected_then_repaired(tmp_path):
    bad = script()
    bad["scenes"][0]["narration"] = bad["narration_full"] = "100个样本中20个通过，通过率20%。"
    out, _, provider = run(tmp_path, [bad, script()])
    assert out.error is None
    assert provider._cursor == 2


def test_missing_qualifier_exhausts_repairs(tmp_path):
    bad = script()
    bad["scenes"][0]["narration"] = bad["narration_full"] = "100个样本中20个通过，通过率20%。"
    out, *_ = run(tmp_path, [bad])
    assert out.error.code == "E_HARD_CHECK"


def test_narration_mismatch_rejected(tmp_path):
    bad = script()
    bad["narration_full"] = "不同旁白"
    out, *_ = run(tmp_path, [bad])
    assert "narration_mismatch" in out.error.message


def test_reference_order_does_not_change_meaning(tmp_path):
    out, *_ = run(tmp_path, [script()], lambda req, inputs: req.input_refs.reverse())
    assert out.error is None
    assert out.payload["brief_ref"]["artifact_type"] == "RunBrief"
    assert out.payload["dossier_ref"]["artifact_type"] == "VerifiedDossier"


def test_expired_dossier_blocks_before_model_call(tmp_path):
    def expire(req, inputs):
        inputs["WF02"].payload["valid_until"] = (utcnow() - timedelta(seconds=1)).isoformat()

    out, _, provider = run(tmp_path, [script()], expire)
    assert out.error.code == "E_EVIDENCE_EXPIRED"
    assert provider._cursor == 0


def test_missing_provider_blocks(tmp_path):
    store = ObjectStore(tmp_path / "objects")
    req, inputs = scripting_inputs(store)
    out = ScriptAdapter().execute(req, inputs, store, {})
    assert out.error.code == "E_CAPABILITY_UNCONFIGURED"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["scenes"][0].update(order="one"),
        lambda d: d["scenes"][0].update(target_duration_ms=-1),
        lambda d: d["scenes"][0].update(target_duration_ms=60001),
        lambda d: d.update(scenes=[None]),
        lambda d: d.update(scenes=[copy.deepcopy(d["scenes"][0])] * 2),
    ],
)
def test_malformed_scene_and_duration_are_blocked(tmp_path, mutate):
    bad = script()
    mutate(bad)
    out, *_ = run(tmp_path, [bad])
    assert out.error.code == "E_HARD_CHECK"


def test_empty_factual_content_is_not_a_completed_script(tmp_path):
    empty = script(text="资料摘录")
    empty["scenes"][0]["claim_ids"] = []
    out, *_ = run(tmp_path, [empty])
    assert out.error.code == "E_HARD_CHECK"
