"""Regression checks for real evidence binding, not source-count heuristics."""

import json
from datetime import timedelta

import pytest
from draft_helpers import claim, config, source, verification_inputs

from automatic_work.contracts import utcnow
from automatic_work.errors import WorkflowError
from automatic_work.storage import ObjectStore
from automatic_work.verification.agent import VerificationAdapter
from automatic_work.verification.calc import evaluate_expression, percentage


def verify(tmp_path, sources=None, claims=None, cfg=None):
    store = ObjectStore(tmp_path / "objects")
    sources = sources(store) if callable(sources) else sources
    req, inputs = verification_inputs(store, sources, claims)
    adapter = VerificationAdapter(config=cfg or config())
    return adapter.execute(req, inputs, store, {}), req, inputs, store


def test_two_registered_independent_sources_verify(tmp_path):
    out, _, _, _ = verify(
        tmp_path,
        lambda s: [source(s), source(s, "s2", host="independent.example.org")],
        [claim(source_ids=["s1", "s2"])],
    )
    assert out.error is None
    assert out.payload["claims"][0]["status"] == "verified"
    assert len(out.payload["claims"][0]["evidence"]) == 2


def test_shared_origin_never_counts_twice(tmp_path):
    out, _, _, _ = verify(
        tmp_path, lambda s: [source(s), source(s, "s2")], [claim(source_ids=["s1", "s2"])]
    )
    assert out.error is None
    assert out.payload["claims"][0]["status"] == "qualified"
    assert out.payload["claims"][0]["origin_groups"] == ["publisher-a"]


def test_single_source_exception_must_be_operator_registered(tmp_path):
    out, _, _, _ = verify(tmp_path)
    c = out.payload["claims"][0]
    assert c["single_source_exception"]["basis"] == "primary-measurement"
    assert c["mandatory_qualifiers"]
    for text in c["mandatory_qualifiers"]:
        assert text in c["allowed_wording"]
    untrusted, *_ = verify(tmp_path / "other", cfg=config(source_policies={}))
    assert untrusted.error.code == "E_CORE_CLAIM_UNRESOLVED"


def test_unrelated_sources_do_not_support_claim(tmp_path):
    out, _, _, _ = verify(
        tmp_path,
        lambda s: [
            source(s, text="服务器正在维护。"),
            source(s, "s2", text="今日开展维护。", host="independent.example.org"),
        ],
        [claim(text="产品性能提升十倍。", kind="capability", source_ids=["s1", "s2"])],
    )
    assert out.error.code == "E_CORE_CLAIM_UNRESOLVED"


def test_clipped_negation_is_not_evidence(tmp_path):
    out, *_ = verify(
        tmp_path,
        lambda s: [source(s, text="没有证据表明产品性能提升十倍。")],
        [claim(text="产品性能提升十倍。", kind="capability")],
    )
    assert out.error


def test_explicit_contradiction_blocks_core(tmp_path):
    out, *_ = verify(
        tmp_path,
        lambda s: [source(s), source(s, "s2", text="更正：该数字被撤回。")],
        [claim(contradictions=[{"source_id": "s2", "quote": "更正：该数字被撤回。"}])],
    )
    assert out.error.code == "E_CORE_CLAIM_UNRESOLVED"


def test_unresolved_core_not_hidden_by_approved_background(tmp_path):
    bad = claim("core", source_ids=[])
    good = claim("background", importance="supporting")
    out, *_ = verify(tmp_path, claims=[bad, good])
    assert out.error.code == "E_CORE_CLAIM_UNRESOLVED"


def test_no_core_is_not_success(tmp_path):
    out, *_ = verify(tmp_path, claims=[claim(importance="supporting")])
    assert out.error


def test_source_check_expiry_and_old_publication_are_distinct(tmp_path):
    old = (utcnow() - timedelta(days=400)).isoformat()
    out, *_ = verify(tmp_path, lambda s: [source(s, published=old)])
    assert out.error is None  # old evidence can be rechecked today
    expired, *_ = verify(
        tmp_path / "expired", lambda s: [source(s, checked=utcnow() - timedelta(days=31))]
    )
    assert expired.error.code == "E_CORE_CLAIM_UNRESOLVED"


def test_dossier_expiry_is_earliest_claim_expiry(tmp_path):
    checked = utcnow() - timedelta(hours=2)
    # Explicitly exercise the event/fast-news window using an admissible numeric high-sensitivity claim.
    store = ObjectStore(tmp_path / "again")
    c = claim()
    c["time_sensitivity"] = "high"
    req, inputs = verification_inputs(store, [source(store, checked=checked)], [c])
    out = VerificationAdapter(config=config()).execute(req, inputs, store, {})
    assert out.error is None
    assert out.payload["valid_until"] == out.payload["claims"][0]["valid_until"]
    assert out.payload["valid_until"] == (checked + timedelta(hours=6)).isoformat()


def test_numeric_mismatch_is_rejected_and_calculation_is_stored(tmp_path):
    text = "100个样本中20个通过，通过率90%。"
    out, _, _, store = verify(tmp_path, lambda s: [source(s, text=text)], [claim(text=text)])
    assert out.error.code == "E_CORE_CLAIM_UNRESOLVED"
    report = json.loads(store.read(out.error.evidence_ref.uri, out.error.evidence_ref.sha256))
    calc_ref = report["claims"][0]["calculation_ref"]
    calc = json.loads(store.read(calc_ref["uri"], calc_ref["sha256"]))
    assert calc["result"] == 20
    assert calc["matches"] is False


def test_correct_numeric_calculation_is_content_addressed(tmp_path):
    out, _, _, store = verify(tmp_path)
    ref = out.payload["claims"][0]["calculation_ref"]
    calculation = json.loads(store.read(ref["uri"], ref["sha256"]))
    assert calculation["result"] == 20
    assert calculation["matches"] is True


def test_plain_number_is_attributed_not_fake_recomputed(tmp_path):
    text = "本次测试共有200个样本。"
    out, _, _, store = verify(tmp_path, lambda s: [source(s, text=text)], [claim(text=text)])
    assert out.payload["claims"][0]["status"] == "qualified"
    ref = out.payload["claims"][0]["calculation_ref"]
    assert json.loads(store.read(ref["uri"], ref["sha256"]))["independent_recalculation"] is False


def test_unbacked_excerpt_or_digest_cannot_pass(tmp_path):
    def tamper(store):
        s = source(store)
        s["content_digest"] = "0" * 64
        return [s]

    out, *_ = verify(tmp_path, tamper)
    assert out.error


def test_artifact_reference_order_is_irrelevant(tmp_path):
    store = ObjectStore(tmp_path / "objects")
    req, inputs = verification_inputs(store)
    req.input_refs.reverse()
    out = VerificationAdapter(config=config()).execute(req, inputs, store, {})
    assert out.payload["research_ref"]["artifact_type"] == "ResearchBundle"
    assert out.payload["brief_ref"]["artifact_type"] == "RunBrief"
    req.input_refs = req.input_refs[:1]
    with pytest.raises(WorkflowError):
        VerificationAdapter(config=config()).execute(req, inputs, store, {})


@pytest.mark.parametrize(
    "expression", ["2**100000", "1/0", "__import__('os')", "9" * 400, "(" * 70 + "1" + ")" * 70]
)
def test_arithmetic_is_bounded(expression):
    with pytest.raises(ValueError):
        evaluate_expression(expression)


def test_arithmetic_normal_and_zero_denominator():
    assert evaluate_expression("2 / 10 * 100") == 20
    assert percentage(2, 0) is None


def test_wrong_ratio_cannot_bypass_math_by_mislabeling_kind(tmp_path):
    text = "100个样本中20个通过，通过率90%。"
    out, *_ = verify(
        tmp_path,
        lambda s: [
            source(s, text=text),
            source(s, "s2", text=text, host="independent.example.org"),
        ],
        [claim(text=text, kind="background", source_ids=["s1", "s2"])],
    )
    assert out.error.code == "E_CORE_CLAIM_UNRESOLVED"
