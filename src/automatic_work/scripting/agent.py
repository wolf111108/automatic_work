"""WF03 evidence-bound script composition, with deterministic visible-text gates.

The model chooses ordering, scenes and visual intent. Factual visible text must
use an approved wording in full. Generic transitions are allowlisted. This
explicit extractive profile avoids pretending an ID subset checks semantics;
free paraphrase/translation requires a separately evaluated semantic reviewer.
"""

import json
import re
from datetime import datetime

from ..adapters import StageOutput
from ..contracts import CheckResult, StageError, utcnow
from ..evidence import normalize, reference_for
from ..providers import ChatRequest, ProviderCallError, generation_record
from .markdown import markdown_blob

MAX_TITLES = 3
MAX_REPAIR_ROUNDS = 2
VISUAL_KINDS = ("licensed", "original_capture", "generated", "diagram")
SAFE_LABELS = {
    "资料解读",
    "事实与来源",
    "本期资料摘要",
    "资料摘录",
    "结语",
    "来源说明",
    "以下为资料摘录。",
    "以上为资料摘录。",
    "内容仅作资料整理。",
}

_INSTRUCTIONS = """Compose a short video script in strict evidence-bound mode.
Use approved allowed_wording strings verbatim, complete, including qualifiers.
Do not paraphrase, translate, add numbers or invent facts. Choose an order and
scene plan. Nonfactual labels/transitions must be from the provided safe_labels.
Each factual narration/on_screen_text needs its approved claim_ids. Titles and
publication text must also be either an entire approved wording or a safe label.
Provide 1..3 titles, unique ascending scene orders, positive durations within the
provided brief. narration_full MUST be the exact concatenation of scene narration.
JSON object only:
{"title_candidates":["资料解读"],"selected_title":"资料解读",
 "premise":"资料解读","narrative_outline":["资料摘录"],
 "scenes":[{"scene_id":"S1","order":1,"purpose":"资料摘录",
 "target_duration_ms":15000,"narration":"<complete allowed_wording>",
 "on_screen_text":["资料摘录"],"claim_ids":["<id>"],"visual_kind":"diagram",
 "visual_brief":"<visual design intent>","animation_requirements":{},
 "music_mood":null,"transition_intent":"cut","disclosure_text":null,
 "source_attribution":null}],"narration_full":"<exact concatenation>",
 "glossary":[],"publication_draft":{"title":"资料解读","description":"资料解读"}}
"""


def _bound_text(text, phrases):
    """Only complete approved chunks and neutral separators, never substrings."""
    if not isinstance(text, str):
        return False
    rest = normalize(text)
    if not rest:
        return False
    choices = sorted({normalize(p) for p in phrases if p}, key=len, reverse=True)
    while rest:
        match = next((p for p in choices if rest.startswith(p)), None)
        if match is None:
            return False
        rest = rest[len(match) :].lstrip(" \n；;，,")
    return True


class ScriptAdapter:
    def __init__(self, provider=None, config=None):
        self.provider, self.config = provider, config

    def execute(self, request, inputs, store, config):
        if "WF02" not in inputs or "WF00" not in inputs:
            return self._blocked("E_DEPENDENCIES", "Scripting requires brief and verified dossier")
        dossier = inputs["WF02"].payload
        brief = inputs["WF00"].payload
        if dossier["brief_ref"] != reference_for(request, "RunBrief"):
            return self._blocked("E_REF_MISMATCH", "Dossier belongs to another brief")
        approved_ids = dossier.get("approved_claim_ids", [])
        claims = {
            c["claim_id"]: c for c in dossier.get("claims", []) if c["claim_id"] in approved_ids
        }
        if not claims or set(claims) != set(approved_ids):
            return self._blocked("E_CORE_CLAIM_UNRESOLVED", "No complete approved claim set")
        try:
            times = [
                datetime.fromisoformat(str(t).replace("Z", "+00:00"))
                for t in [dossier["valid_until"], *(c["valid_until"] for c in claims.values())]
            ]
            if any(t.tzinfo is None or t <= utcnow() for t in times):
                return self._blocked("E_EVIDENCE_EXPIRED", "Dossier or claim must be checked again")
        except (ValueError, TypeError, KeyError):
            return self._blocked("E_EVIDENCE_EXPIRED", "Invalid evidence validity time")
        if any(
            c.get("status") not in ("verified", "qualified") or not c.get("allowed_wording")
            for c in claims.values()
        ):
            return self._blocked(
                "E_HARD_CHECK", "Every approved claim needs an explicit permitted wording"
            )
        if self.provider is None:
            return self._blocked("E_CAPABILITY_UNCONFIGURED", "No script provider configured")
        data = json.dumps(
            {
                "claims": list(claims.values()),
                "safe_labels": sorted(SAFE_LABELS),
                "production_profile": brief["production_profile"],
            },
            ensure_ascii=False,
        )
        generations, violations, payload = [], [], None
        for round_index in range(1 + MAX_REPAIR_ROUNDS):
            # Previous output is untrusted data, never promoted to the instruction zone.
            prompt_data = data + "\nValidation errors: " + json.dumps(violations)
            chat = ChatRequest(
                instructions=_INSTRUCTIONS,
                data=prompt_data,
                request_key=f"{request.task_id}:script:{round_index}",
            )
            try:
                response = self.provider.complete(chat)
            except ProviderCallError:
                out = self._blocked(
                    "E_PROVIDER_UNKNOWN", "Provider outcome requires reconciliation"
                )
                out.generations, out.cost_unknown = generations, True
                return out
            generations.append(generation_record(response, chat, request))
            try:
                draft = json.loads(response.content)
            except (json.JSONDecodeError, TypeError):
                violations = ["invalid_json"]
                continue
            violations = self._validate(draft, claims, approved_ids, brief)
            if not violations:
                payload = self._finalize(draft, dossier, request)
                break
        if payload is None:
            out = self._blocked(
                "E_HARD_CHECK", "Script rejected after bounded repair: " + ", ".join(violations)
            )
            out.generations = generations
            return out
        blob, _ = markdown_blob(store, payload)
        payload["publication_draft"]["markdown_view_ref"] = (
            blob.model_dump(mode="json") if hasattr(blob, "model_dump") else blob
        )
        return StageOutput(
            payload=payload,
            generations=generations,
            checks=[
                self._check("facts_bound", "all visible facts use complete approved wordings"),
                self._check(
                    "qualifiers_preserved", "mandatory qualifiers remain inside bound wordings"
                ),
                self._check("narration_consistent", "full narration equals ordered scenes"),
                self._check("dossier_current", "dossier and every used claim are unexpired"),
            ],
        )

    def _validate(self, draft, claims, approved_ids, brief=None):
        if not isinstance(draft, dict):
            return ["invalid_object"]
        errors = []
        titles = draft.get("title_candidates")
        scenes = draft.get("scenes")
        if (
            not isinstance(titles, list)
            or not 1 <= len(titles) <= MAX_TITLES
            or not all(isinstance(x, str) for x in titles)
        ):
            return ["invalid_titles"]
        if draft.get("selected_title") not in titles:
            errors.append("selected_title_missing")
        permitted = [c.get("allowed_wording") for c in claims.values() if c.get("allowed_wording")]
        if any(not _bound_text(t, permitted + list(SAFE_LABELS)) for t in titles):
            errors.append("title_unapproved_fact")
        if (
            not isinstance(scenes, list)
            or not scenes
            or len(scenes) > 30
            or not all(isinstance(s, dict) for s in scenes)
        ):
            return errors + ["invalid_scenes"]
        ids, orders = [s.get("scene_id") for s in scenes], [s.get("order") for s in scenes]
        if not all(isinstance(i, str) and i for i in ids) or len(set(str(i) for i in ids)) != len(
            ids
        ):
            errors.append("invalid_scene_ids")
        if not all(type(o) is int and o >= 1 for o in orders) or orders != list(
            range(1, len(scenes) + 1)
        ):
            errors.append("invalid_scene_order")
        for scene in scenes:
            cids = scene.get("claim_ids")
            if not isinstance(cids, list) or not all(isinstance(cid, str) for cid in cids):
                errors.append("invalid_claim_ids")
                continue
            if not set(cids) <= set(approved_ids):
                errors.append("unapproved_claim_ids")
            words = [claims[cid].get("allowed_wording") for cid in cids if cid in claims]
            narration = scene.get("narration")
            visible = scene.get("on_screen_text", [])
            if not isinstance(visible, list) or not all(isinstance(x, str) for x in visible):
                errors.append("invalid_on_screen_text")
                visible = []
            if any(not _bound_text(t, words + list(SAFE_LABELS)) for t in [narration, *visible]):
                errors.append("visible_text_unapproved_fact")
            for cid in cids:
                claim = claims.get(cid, {})
                if claim.get("allowed_wording") and normalize(
                    claim["allowed_wording"]
                ) not in normalize(narration):
                    errors.append("citation_without_claim_text")
                if any(q not in str(narration) for q in claim.get("mandatory_qualifiers", [])):
                    errors.append("missing_qualifier")
            if scene.get("visual_kind") not in VISUAL_KINDS:
                errors.append("invalid_visual_kind")
            duration = scene.get("target_duration_ms")
            if type(duration) is not int or not 1 <= duration <= 90000:
                errors.append("invalid_duration")
            # Numeric visual specifications cannot introduce unapproved measurements.
            known_numbers = set(re.findall(r"\d+(?:\.\d+)?", " ".join(w for w in words if w)))
            if (
                not set(re.findall(r"\d+(?:\.\d+)?", str(scene.get("visual_brief", ""))))
                <= known_numbers
            ):
                errors.append("visual_unapproved_number")
            disclosure = scene.get("disclosure_text")
            if disclosure not in (None, "", "示意图", "资料摘录", "AI生成示意"):
                errors.append("unapproved_disclosure")
        used_ids = {
            cid
            for scene in scenes
            for cid in (scene.get("claim_ids") or [])
            if isinstance(scene.get("claim_ids"), list) and isinstance(cid, str)
        }
        core_ids = {cid for cid, claim in claims.items() if claim.get("importance") == "core"}
        if not used_ids or not core_ids <= used_ids:
            errors.append("core_claims_missing")
        joined = "".join(
            s.get("narration", "") for s in scenes if isinstance(s.get("narration"), str)
        )
        if draft.get("narration_full") != joined:
            errors.append("narration_mismatch")
        if brief and not any("duration" in e for e in errors):
            total = sum(s["target_duration_ms"] for s in scenes)
            profile = brief["production_profile"]
            if not profile["duration_min_s"] * 1000 <= total <= profile["duration_max_s"] * 1000:
                errors.append("duration_outside_brief")
        publication = draft.get("publication_draft", {})
        if not isinstance(publication, dict):
            errors.append("invalid_publication")
        else:
            for field in ("title", "description", "draft_text"):
                if field in publication and not _bound_text(
                    publication[field], permitted + list(SAFE_LABELS)
                ):
                    errors.append("publication_unapproved_fact")
            if publication.get("hashtags", []) not in ([], ["资料解读"]):
                errors.append("unapproved_hashtag")
        for field in ("premise",):
            if field in draft and not _bound_text(draft[field], permitted + list(SAFE_LABELS)):
                errors.append("metadata_unapproved_fact")
        if not isinstance(draft.get("narrative_outline", []), list) or any(
            not _bound_text(t, permitted + list(SAFE_LABELS))
            for t in draft.get("narrative_outline", [])
        ):
            errors.append("outline_unapproved_fact")
        if draft.get("glossary") not in (None, []):
            errors.append("glossary_requires_separate_review")
        return sorted(set(errors))

    def _finalize(self, draft, dossier, request):
        scenes, assets, coverage = [], [], []
        sources = {s["source_id"]: s["publisher"] for s in dossier.get("sources", [])}
        claims = {c["claim_id"]: c for c in dossier["claims"]}
        for scene in draft["scenes"]:
            scene = dict(scene)
            scene.setdefault("animation_requirements", {})
            for field in (
                "music_mood",
                "transition_intent",
                "disclosure_text",
                "source_attribution",
            ):
                scene.setdefault(field, None)
            scene["source_attribution"] = (
                "；".join(
                    sorted(
                        {
                            sources[sid]
                            for cid in scene["claim_ids"]
                            for sid in claims[cid]["support_source_ids"]
                            if sid in sources
                        }
                    )
                )
                or None
            )
            scenes.append(scene)
            assets.append(
                {
                    "request_id": f"visual-{scene['scene_id']}",
                    "scene_id": scene["scene_id"],
                    "kind": scene["visual_kind"],
                    "requirements": {
                        "brief": scene.get("visual_brief", ""),
                        "claim_ids": scene["claim_ids"],
                    },
                    "rights_requirements": ["licensed_or_owned", "verify_before_render"],
                    "fallback": "original diagram with approved facts",
                }
            )
            for cid in scene["claim_ids"]:
                coverage.append(
                    {
                        "claim_id": cid,
                        "scene_ids": [scene["scene_id"]],
                        "text_locations": [scene["scene_id"]],
                        "qualifiers_present": list(claims[cid].get("mandatory_qualifiers", [])),
                    }
                )
        publication = {
            "title": draft["selected_title"],
            "description": draft.get("publication_draft", {}).get("description", "资料解读"),
            "hashtags": ["资料解读"],
            "attributions": sorted(set(sources.values())),
            "aigc_declaration_plan": {"text_assisted": True, "publish_enabled": False},
        }
        return {
            "brief_ref": reference_for(request, "RunBrief"),
            "dossier_ref": reference_for(request, "VerifiedDossier"),
            "title_candidates": draft["title_candidates"],
            "selected_title": draft["selected_title"],
            "premise": draft.get("premise", "资料解读"),
            "narrative_outline": draft.get("narrative_outline", []),
            "scenes": scenes,
            "narration_full": "".join(s["narration"] for s in scenes),
            "glossary": [],
            "publication_draft": publication,
            "fact_coverage": coverage,
            "asset_requests": assets,
            "total_target_duration_ms": sum(s["target_duration_ms"] for s in scenes),
        }

    def _ref(self, request, index):
        return reference_for(request, ("RunBrief", "VerifiedDossier")[index])

    def _blocked(self, code, message):
        return StageOutput(
            error=StageError(code=code, category="contract", retryable=False, message=message)
        )

    def _check(self, check_id, reason):
        return CheckResult(
            check_id=check_id,
            status="pass",
            severity="critical",
            evidence_refs=[],
            measured_value=None,
            expected_rule=check_id,
            reason=reason,
            checker="script-agent-0.3.1",
            checked_at=utcnow(),
        )
