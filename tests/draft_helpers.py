"""Grounded fixtures; quotes and proportions deliberately agree with actual bytes."""

import hashlib
import json
from datetime import timedelta
from types import SimpleNamespace

from automatic_work.config import RuntimeConfig
from automatic_work.contracts import ArtifactRef, utcnow
from automatic_work.engine import Engine, RunInput
from automatic_work.providers import StubChatProvider
from automatic_work.research.fetchers import FetchClient
from automatic_work.research.ssrf import UrlGuard

FACT = "100个样本中20个通过，通过率20%。"
URL = "https://news.example.org/report"
PAGE = f"<html><head><title>Report</title></head><body><p>{FACT}</p></body></html>".encode()
POLICIES = {
    "news.example.org": {
        "source_type": "primary",
        "origin_group_id": "publisher-a",
        "single_source_basis": "primary-measurement",
        "scope": "original sample count",
        "single_source_kinds": ["numeric"],
        "path_prefix": "/",
    },
    "independent.example.org": {"source_type": "research", "origin_group_id": "publisher-b"},
}


def config(**overrides):
    values = dict(
        environment="draft",
        research_mode="real",
        verification_mode="real",
        script_mode="real",
        content_budget_minor=100,
        daily_budget_minor=200,
        tool_max_calls=8,
        source_policies=POLICIES,
    )
    values.update(overrides)
    return RuntimeConfig(**values).validate()


def source(store, sid="s1", text=FACT, host="news.example.org", checked=None, published=None):
    text_ref = store.blob(text.encode(), "text/plain").model_dump(mode="json")
    return dict(
        source_id=sid,
        canonical_url=f"https://{host}/report",
        publisher=host,
        source_type="report",
        retrieved_at=(checked or utcnow()).isoformat(),
        published_at=published,
        event_at=None,
        origin_group_id=f"untrusted-{sid}",
        snapshot_ref=text_ref,
        extracted_text_ref=text_ref,
        snapshot_limit_reason=None,
        locator=f"https://{host}/report",
        excerpt=text,
        content_digest=hashlib.sha256(text.encode()).hexdigest(),
        access_basis="fixture",
        rights_ref=None,
    )


def claim(cid="c1", text=FACT, source_ids=None, kind="numeric", importance="core", **extra):
    source_ids = ["s1"] if source_ids is None else source_ids
    return dict(
        claim_id=cid,
        text=text,
        source_ids=source_ids,
        evidence=[{"source_id": sid, "quote": text} for sid in source_ids],
        kind=kind,
        importance=importance,
        time_sensitivity="low",
        context="100 samples; number passing; same observation window",
        **extra,
    )


def ref(store, typ, ident):
    uri, digest = store.put(json.dumps({"fixture_ref": ident}).encode())
    return ArtifactRef(
        artifact_id=ident,
        artifact_type=typ,
        revision=1,
        schema_version="1.0.0",
        uri=uri,
        sha256=digest,
    )


def verification_inputs(store, sources=None, claims=None):
    brief = ref(store, "RunBrief", "brief")
    research = ref(store, "ResearchBundle", "research")
    request = SimpleNamespace(
        input_refs=[brief, research],
        task_id="verify",
        policy_bundle_ref=store.snapshot("policy", {}),
    )
    bundle = dict(
        brief_ref=brief.model_dump(mode="json"),
        sources=sources if sources is not None else [source(store)],
        claims_to_check=claims if claims is not None else [claim()],
    )
    return request, {
        "WF00": SimpleNamespace(payload=brief_payload()),
        "WF01": SimpleNamespace(payload=bundle),
    }


def brief_payload():
    return {"production_profile": {"duration_min_s": 15, "duration_max_s": 60}}


def wording(text=FACT, host="news.example.org"):
    return f"据{host}，{text}（单一来源，仅转述原始记录）"


def approved_claim(cid="c1", text=FACT, qualified=True):
    return dict(
        claim_id=cid,
        statement=text,
        status="qualified" if qualified else "verified",
        allowed_wording=wording(text) if qualified else text,
        mandatory_qualifiers=["单一来源", "仅转述原始记录"] if qualified else [],
        support_source_ids=["s1"],
        valid_until=(utcnow() + timedelta(hours=6)).isoformat(),
    )


def scripting_inputs(store, claims=None):
    brief = ref(store, "RunBrief", "brief")
    dossier = ref(store, "VerifiedDossier", "dossier")
    request = SimpleNamespace(
        input_refs=[brief, dossier],
        task_id="script",
        policy_bundle_ref=store.snapshot("policy", {}),
    )
    claims = claims if claims is not None else [approved_claim()]
    payload = dict(
        brief_ref=brief.model_dump(mode="json"),
        claims=claims,
        approved_claim_ids=[c["claim_id"] for c in claims],
        sources=[source(store)],
        valid_until=(utcnow() + timedelta(hours=6)).isoformat(),
    )
    return request, {
        "WF00": SimpleNamespace(payload=brief_payload()),
        "WF02": SimpleNamespace(payload=payload),
    }


def script(text=None, cid="c1"):
    text = wording() if text is None else text
    return {
        "title_candidates": ["资料解读"],
        "selected_title": "资料解读",
        "premise": "资料解读",
        "narrative_outline": ["资料摘录"],
        "scenes": [
            {
                "scene_id": "S1",
                "order": 1,
                "purpose": "资料摘录",
                "target_duration_ms": 15000,
                "narration": text,
                "on_screen_text": ["资料摘录"],
                "claim_ids": [cid],
                "visual_kind": "diagram",
                "visual_brief": "示意图",
                "animation_requirements": {},
                "music_mood": None,
                "transition_intent": "cut",
                "disclosure_text": "示意图",
                "source_attribution": None,
            }
        ],
        "narration_full": text,
        "glossary": [],
        "publication_draft": {"title": "资料解读", "description": "资料解读"},
    }


def research_reply(text=FACT, kind="numeric", sources=None):
    return json.dumps(
        {
            "action": "done",
            "candidates": [
                {"title": "资料解读", "angle": "资料摘录", "audience_value": "可回查的原始资料"}
            ],
            "claims": [
                {
                    "text": text,
                    "kind": kind,
                    "importance": "core",
                    "time_sensitivity": "low",
                    "context": "sample counts and reported percentage",
                    "evidence": [
                        {"source_id": sid, "quote": text} for sid in (sources or ["src-1"])
                    ],
                }
            ],
        },
        ensure_ascii=False,
    )


def install_fetch_mocks(monkeypatch, table=None):
    table = table or {URL: PAGE}
    monkeypatch.setattr(UrlGuard, "public_addresses", lambda self, url: ["93.184.216.34"])

    def transport(self, url, timeout):
        return (
            (200, {"content-type": "text/html"}, table[url])
            if url in table
            else (404, {}, b"not found")
        )

    monkeypatch.setattr(FetchClient, "_default_transport", transport)


def engine(tmp_path, monkeypatch, provider=None, cfg=None):
    install_fetch_mocks(monkeypatch)
    provider = provider or StubChatProvider(
        [research_reply(), json.dumps(script(cid="claim-1"), ensure_ascii=False)]
    )
    # Default engine composition creates adapters; only external network/model boundaries are replaced.
    return Engine(tmp_path / "runtime", config=cfg or config(), provider=provider)


def spec(key="draft", **kw):
    return RunInput(schedule_key=key, topic="样本调研", sources=[URL], **kw)
