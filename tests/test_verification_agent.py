"""WF02 Verification Agent tests: rule-based adjudication, no model verdicts."""

import json
from datetime import timedelta

import pytest

from automatic_work.config import DRAFT, RuntimeConfig
from automatic_work.contracts import utcnow
from automatic_work.payloads import ResearchBundle, VerifiedDossier
from automatic_work.providers import StubChatProvider
from automatic_work.verification.agent import VerificationAdapter
from automatic_work.verification.calc import evaluate_expression, percentage


def draft_cfg():
    return RuntimeConfig(
        environment=DRAFT, research_mode="real", verification_mode="real"
    ).validate()


def make_research_payload(sources, claims, candidates_title="t"):
    return {
        "brief_ref": _artifact_ref("brief"),
        "candidates": [
            {
                "candidate_id": "c1",
                "title": candidates_title,
                "angle": "a",
                "audience_value": "v",
                "source_ids": [s["source_id"] for s in sources],
                "duplicate_check": "applied",
                "risk_flags": [],
                "estimated_cost": None,
                "selection_reason": "test",
            }
        ],
        "selected_candidate_id": "c1",
        "sources": sources,
        "claims_to_check": claims,
        "rejected_candidates": [],
        "collection_log_ref": _blob_ref(),
        "freshness_summary": {
            "last_collected_at": utcnow().isoformat(),
            "oldest_core_source_at": None,
            "known_gaps": [],
        },
    }


def _artifact_ref(prefix):
    return {
        "artifact_id": f"{prefix}-0001",
        "artifact_type": "RunBrief" if prefix == "brief" else "ResearchBundle",
        "revision": 1,
        "schema_version": "1.0.0",
        "uri": f"object://sha256/{'a' * 64}",
        "sha256": "a" * 64,
    }


def _blob_ref():
    return {
        "blob_id": "blob-1",
        "uri": f"object://sha256/{'b' * 64}",
        "sha256": "b" * 64,
        "bytes": 10,
        "media_type": "application/json",
        "created_at": utcnow().isoformat(),
        "access_class": "internal",
        "retention_class": "fixture",
        "rights_ref": None,
    }


def source(sid, group, excerpt, published=None, publisher="news.example.org"):
    return {
        "source_id": sid,
        "canonical_url": f"https://{publisher}/{sid}",
        "publisher": publisher,
        "source_type": "primary",
        "retrieved_at": utcnow().isoformat(),
        "published_at": published or (utcnow() - timedelta(hours=1)).isoformat(),
        "event_at": None,
        "origin_group_id": group,
        "snapshot_ref": _blob_ref(),
        "snapshot_limit_reason": None,
        "locator": f"https://{publisher}/{sid}",
        "excerpt": excerpt,
        "content_digest": "c" * 64,
        "access_basis": "public",
        "rights_ref": None,
    }


def claim(cid, text, sids, kind="numeric", importance="core", sensitivity="medium"):
    return {
        "claim_id": cid,
        "text": text,
        "kind": kind,
        "source_ids": sids,
        "importance": importance,
        "time_sensitivity": sensitivity,
        "context": "",
    }


def run_verification(tmp_path, sources, claims, script=None):
    cfg = draft_cfg()
    payload = make_research_payload(sources, claims)
    ResearchBundle.model_validate(payload)
    from automatic_work.storage import ObjectStore

    store = ObjectStore(tmp_path / "objects")
    from automatic_work.contracts import ArtifactEnvelope, Producer, Validation
    from automatic_work.stages import STAGES

    def envelope(stage):
        return ArtifactEnvelope(
            artifact_type=STAGES[stage].artifact_type,
            artifact_id=f"{stage}-artifact",
            revision=1,
            run_id="run-1",
            content_id="content-1",
            stage_id=stage,
            created_at=utcnow(),
            producer=Producer(role=STAGES[stage].role, agent_id="test", implementation_version="0"),
            input_refs=[],
            policy_bundle_ref=_version(),
            strategy_ref=_version(),
            memory_snapshot_ref=_version(),
            skill_refs=[],
            payload=payload if stage == "WF01" else {},
            attachments=[],
            validation=Validation(
                schema_valid=True, checked_at=utcnow(), validator_version="0", report_ref=None
            ),
            data_classification="internal",
            audit_refs=[],
        )

    provider = StubChatProvider(script) if script is not None else None
    adapter = VerificationAdapter(provider=provider, config=cfg)

    class Req:
        task_id = "t1"
        input_refs = []

    out = adapter.execute(request=Req(), inputs={"WF01": envelope("WF01")}, store=store, config={})
    # research_ref comes from request input refs; patch for validation when payload exists
    if out.payload is not None:
        ResearchBundle.model_validate(payload)
        VerifiedDossier.model_validate(out.payload)
    return out


def _version():
    from automatic_work.contracts import VersionRef

    return VersionRef(id="v", version="1.0.0", digest="0" * 64, uri="internal://v")


# --- deterministic calculation -------------------------------------------


def test_expression_evaluation_rejects_injection():
    assert evaluate_expression("2 / 10 * 100") == 20.0
    with pytest.raises(ValueError):
        evaluate_expression("__import__('os').system('id')")
    with pytest.raises(ValueError):
        evaluate_expression("1/0")
    assert percentage(4, 20) == 20.0
    assert percentage(1, 0) is None


# --- verdict mapping ------------------------------------------------------


def test_two_independent_origin_groups_verify(tmp_path):
    out = run_verification(
        tmp_path,
        sources=[
            source("s1", "origin-a", "survey found 65 percent prefer explainers"),
            source("s2", "origin-b", "the same survey: 65 percent", publisher="other.example.org"),
        ],
        claims=[claim("c1", "65 percent of respondents prefer explainers", ["s1", "s2"])],
    )
    assert out.error is None
    entry = out.payload["claims"][0]
    assert entry["status"] == "verified"
    assert entry["usage"] == "assert"
    assert "c1" in out.payload["approved_claim_ids"]


def test_syndicated_reposts_do_not_count_as_independent(tmp_path):
    """T04: three reposts of one release are one origin group -> qualified, not verified."""
    out = run_verification(
        tmp_path,
        sources=[
            source("s1", "origin-a", "announcement text"),
            source("s2", "origin-a", "announcement text", publisher="repost1.example.org"),
            source("s3", "origin-a", "announcement text", publisher="repost2.example.org"),
        ],
        claims=[claim("c1", "the agency announced the program", ["s1", "s2", "s3"], kind="event")],
    )
    entry = out.payload["claims"][0]
    assert entry["status"] == "qualified"
    assert len(entry["origin_groups"]) == 1
    assert entry["single_source_exception"]["required_attribution"]


def test_qualified_claim_carries_mandatory_qualifiers(tmp_path):
    out = run_verification(
        tmp_path,
        sources=[source("s1", "origin-a", "single report on enrollment")],
        claims=[claim("c1", "enrollment increased 12 percent", ["s1"])],
    )
    entry = out.payload["claims"][0]
    assert entry["status"] == "qualified"
    assert entry["mandatory_qualifiers"]
    assert entry["allowed_wording"]


def test_contradicting_evidence_forces_contested(tmp_path):
    out = run_verification(
        tmp_path,
        sources=[
            source("s1", "origin-a", "enrollment increased 12 percent"),
            source("s2", "origin-b", "agency retracted the report and denied the increase"),
        ],
        claims=[
            claim("c1", "enrollment increased 12 percent", ["s1"]),
            claim(
                "c2", "independent stable fact", ["s2"], kind="background", importance="supporting"
            ),
        ],
    )
    entry = next(c for c in out.payload["claims"] if c["claim_id"] == "c1")
    assert entry["status"] == "contested"
    assert out.payload["risk_level"] == "high"


def test_no_supporting_source_is_unsupported(tmp_path):
    out = run_verification(
        tmp_path,
        sources=[source("s1", "origin-a", "unrelated content entirely")],
        claims=[
            claim("c1", "core statement with support", ["s1"], kind="event"),
            claim(
                "c2", "something not in any excerpt", [], kind="background", importance="supporting"
            ),
        ],
    )
    entry = next(c for c in out.payload["claims"] if c["claim_id"] == "c2")
    assert entry["status"] == "unsupported"
    assert "c2" in out.payload["excluded_claim_ids"]


def test_stale_evidence_expires(tmp_path):
    old = (utcnow() - timedelta(hours=30)).isoformat()
    out = run_verification(
        tmp_path,
        sources=[source("s1", "origin-a", "fast moving event report", published=old)],
        claims=[
            claim("c1", "stable background fact", ["s1"], kind="background", importance="core"),
            claim(
                "c2",
                "the event happened",
                ["s1"],
                kind="event",
                sensitivity="high",
                importance="supporting",
            ),
        ],
    )
    entry = next(c for c in out.payload["claims"] if c["claim_id"] == "c2")
    assert entry["status"] == "expired"


def test_numeric_claim_requires_recomputation_for_assertion(tmp_path):
    out = run_verification(
        tmp_path,
        sources=[
            source("s1", "origin-a", "2 of 10 respondents chose A, which is 20 percent"),
            source(
                "s2",
                "origin-b",
                "confirmed 2 of 10 chose A, 20 percent",
                publisher="other.example.org",
            ),
        ],
        claims=[claim("c1", "2 of 10 respondents chose A, which is 20 percent", ["s1", "s2"])],
    )
    entry = out.payload["claims"][0]
    # recomputation record present -> verified with calculation_ref
    assert entry["status"] == "verified"
    assert entry["calculation_ref"] is not None
    assert entry["calculation_ref"]["result"] == 20.0


def test_core_claim_without_evidence_blocks(tmp_path):
    """T05: core claims without evidence block instead of passing silently."""
    out = run_verification(
        tmp_path,
        sources=[source("s1", "origin-a", "irrelevant excerpt")],
        claims=[claim("c1", "unsupported core statement", [], kind="event")],
    )
    assert out.error is not None
    assert out.error.code == "E_CORE_CLAIM_UNRESOLVED"


def test_model_never_decides_verdicts(tmp_path):
    """Even a model claiming 'this is true' cannot flip a rule-based verdict."""
    flatter = json.dumps({"splits": []})  # model only ever sees splitting requests, never verdicts
    out = run_verification(
        tmp_path,
        sources=[source("s1", "origin-a", "text")],
        claims=[
            claim("c1", "core supported statement", ["s1"], kind="event"),
            claim("c2", "claim with no source", [], kind="background", importance="supporting"),
        ],
        script=[flatter],
    )
    entry = next(c for c in out.payload["claims"] if c["claim_id"] == "c2")
    assert entry["status"] in ("unsupported", "expired", "contested")


def test_compound_claim_split_preserves_parent(tmp_path):
    split = json.dumps(
        {
            "splits": [
                {"parent": "c1", "text": "Part A is true"},
                {"parent": "c1", "text": "Part B is true"},
            ]
        }
    )
    out = run_verification(
        tmp_path,
        sources=[
            source("s1", "origin-a", "Part A is true and Part B is true"),
            source("s2", "origin-b", "Part A is true; Part B is true", publisher="o.example.org"),
        ],
        claims=[
            claim(
                "c1",
                "Part A is true and therefore Part B is true",
                ["s1", "s2"],
                kind="background",
            )
        ],
        script=[split],
    )
    assert out.error is None
    ids = {c["claim_id"] for c in out.payload["claims"]}
    assert "c1" in ids
    assert any(str(c.get("parent_claim_id")) == "c1" for c in out.payload["claims"])
