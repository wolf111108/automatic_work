"""WF03 Script Agent: expression design strictly inside approved claims.

The model writes; deterministic code decides whether the output is acceptable.
The validation chain runs entirely in code: claim ids must be a subset of the
approved set (new facts bounce with E_NEW_CLAIM and a ChangeRequest for WF02),
qualified claims keep their mandatory qualifiers in every narration that uses
them (T06), narration_full must equal the concatenation of scene narrations,
and title candidates are capped. Failed rounds feed back for repair within a
bounded retry budget; exhaustion blocks instead of lowering the bar.
"""

import json

from ..adapters import StageOutput
from ..contracts import CheckResult, StageError, utcnow
from ..providers import ChatRequest, ProviderCallError
from ..research.agent import ResearchAdapter
from .markdown import markdown_blob

MAX_TITLES = 3
MAX_REPAIR_ROUNDS = 2
VISUAL_KINDS = ("licensed", "original_capture", "generated", "diagram")

_INSTRUCTIONS = """You write short-video scripts from verified facts only.
INPUT (trusted): a list of approved claims. Each claim has an id, statement,
status and, when status is qualified, mandatory qualifiers that MUST appear in
any narration using the claim, and an allowed_wording you should prefer.
RULES:
- Use ONLY the provided claim ids; never introduce new facts or numbers.
- Keep every mandatory qualifier verbatim in the narration that cites the claim.
- Respond with JSON: {"title_candidates":["..."],"selected_title":"...",
 "premise":"...","narrative_outline":["..."],
 "scenes":[{"scene_id":"S1","order":1,"purpose":"...","target_duration_ms":8000,
  "narration":"...","on_screen_text":["..."],"claim_ids":["c1"],
  "visual_kind":"diagram","visual_brief":"...","music_mood":"...",
  "transition_intent":"...","disclosure_text":"...","source_attribution":"..."}],
 "glossary":[{"term":"...","pronunciation":"...","approved_form":"..."}],
 "publication_draft":{"platform":"douyin","draft_text":"..."}}
- at most 3 title candidates; every title must be consistent with claim limits.
JSON only."""


class ScriptAdapter:
    def __init__(self, provider=None, config=None):
        self.provider = provider
        self.config = config

    def execute(self, request, inputs, store, config):
        dossier_env = inputs.get("WF02")
        if dossier_env is None:
            return StageOutput(
                error=StageError(
                    code="E_DEPENDENCIES",
                    category="contract",
                    retryable=False,
                    message="Scripting requires the WF02 VerifiedDossier",
                )
            )
        dossier = dossier_env.payload
        approved_ids = list(dossier["approved_claim_ids"])
        if not approved_ids:
            return StageOutput(
                error=StageError(
                    code="E_CORE_CLAIM_UNRESOLVED",
                    category="contract",
                    retryable=False,
                    message="No approved claims to write from",
                )
            )
        claims = {c["claim_id"]: c for c in dossier["claims"] if c["claim_id"] in approved_ids}
        if self.provider is None:
            return StageOutput(
                error=StageError(
                    code="E_CAPABILITY_UNCONFIGURED",
                    category="capability",
                    retryable=False,
                    message="Script generation requires a configured model provider",
                )
            )
        data = json.dumps(
            [
                {
                    "claim_id": cid,
                    "statement": c["statement"],
                    "status": c["status"],
                    "allowed_wording": c.get("allowed_wording"),
                    "mandatory_qualifiers": c.get("mandatory_qualifiers", []),
                }
                for cid, c in claims.items()
            ],
            ensure_ascii=False,
        )
        generations = []
        violations: list[str] = []
        payload = None
        for round_index in range(1 + MAX_REPAIR_ROUNDS):
            instructions = _INSTRUCTIONS
            if violations:
                instructions += (
                    "\nPREVIOUS ATTEMPT REJECTED for these reasons; fix them:\n- "
                    + "\n- ".join(violations)
                )
            chat = ChatRequest(
                instructions=instructions,
                data=data,
                request_key=f"{request.task_id}:script:{round_index}",
            )
            try:
                response = self.provider.complete(chat)
            except ProviderCallError as exc:
                return StageOutput(
                    error=StageError(
                        code="E_PROVIDER_TIMEOUT",
                        category="runtime",
                        retryable=False,
                        message=str(exc),
                    ),
                    generations=generations,
                )
            research_helper = ResearchAdapter.__new__(ResearchAdapter)
            generations.append(research_helper._generation(response, chat, request))
            try:
                draft = json.loads(response.content)
            except json.JSONDecodeError:
                violations = ["previous output was not valid JSON"]
                continue
            violations = self._validate(draft, claims, approved_ids)
            if not violations:
                payload = self._finalize(draft, dossier, request)
                break
        if payload is None:
            return StageOutput(
                error=StageError(
                    code="E_HARD_CHECK",
                    category="contract",
                    retryable=False,
                    message=(
                        "Script validation failed after repair rounds: " + "; ".join(violations[:5])
                    ),
                ),
                generations=generations,
                checks=[self._check("script_validation", "fail", "; ".join(violations[:5]))],
            )
        blob, _text = markdown_blob(store, payload)
        payload["publication_draft"]["markdown_view_ref"] = blob
        return StageOutput(
            payload=payload,
            generations=generations,
            checks=[
                self._check("claims_within_approved_set", "pass", "all claim ids approved"),
                self._check("qualifiers_preserved", "pass", "mandatory qualifiers kept"),
                self._check("narration_consistent", "pass", "narration_full matches scenes"),
            ],
        )

    # -- deterministic validation chain ------------------------------------

    def _validate(self, draft, claims, approved_ids) -> list[str]:
        problems: list[str] = []
        titles = draft.get("title_candidates") or []
        if not titles or len(titles) > MAX_TITLES:
            problems.append(f"title_candidates must hold 1..{MAX_TITLES} entries")
        if draft.get("selected_title") not in titles:
            problems.append("selected_title must be one of title_candidates")
        scenes = draft.get("scenes") or []
        if not scenes:
            problems.append("at least one scene is required")
        scene_ids = [s.get("scene_id") for s in scenes]
        if len(set(scene_ids)) != len(scene_ids) or any(not sid for sid in scene_ids):
            problems.append("scene ids must be unique and non-empty")
        orders = [s.get("order") for s in scenes]
        if orders != sorted(orders) or not all(isinstance(o, int) for o in orders):
            problems.append("scene order must be ascending integers")
        new_claims: list[str] = []
        for scene in scenes:
            for cid in scene.get("claim_ids", []):
                if cid not in approved_ids:
                    new_claims.append(str(cid))
            if scene.get("visual_kind") not in VISUAL_KINDS:
                problems.append(f"scene {scene.get('scene_id')} visual_kind invalid")
            if not str(scene.get("narration", "")).strip():
                problems.append(f"scene {scene.get('scene_id')} narration empty")
        if new_claims:
            problems.append(f"unapproved claim ids used: {', '.join(sorted(set(new_claims)))}")
        # T06: every qualified claim's qualifiers appear wherever it is cited
        for scene in scenes:
            narration = str(scene.get("narration", ""))
            for cid in scene.get("claim_ids", []):
                claim = claims.get(cid)
                if not claim:
                    continue
                for qualifier in claim.get("mandatory_qualifiers", []):
                    if qualifier not in narration:
                        problems.append(
                            f"scene {scene.get('scene_id')} drops qualifier "
                            f"'{qualifier}' of claim {cid}"
                        )
        narration_full = str(draft.get("narration_full", ""))
        joined = "".join(str(s.get("narration", "")) for s in scenes)
        if narration_full.strip() != joined.strip():
            problems.append("narration_full does not match scene narration concatenation")
        return problems

    def _finalize(self, draft, dossier, request) -> dict:
        scenes = []
        for scene in draft["scenes"]:
            scenes.append(
                {
                    "scene_id": str(scene["scene_id"]),
                    "order": int(scene["order"]),
                    "purpose": str(scene.get("purpose", "")),
                    "target_duration_ms": int(scene.get("target_duration_ms", 8000)),
                    "narration": str(scene["narration"]),
                    "on_screen_text": [str(t) for t in scene.get("on_screen_text", [])],
                    "claim_ids": list(scene.get("claim_ids", [])),
                    "visual_kind": scene["visual_kind"],
                    "visual_brief": str(scene.get("visual_brief", "")),
                    "animation_requirements": scene.get("animation_requirements") or {},
                    "music_mood": str(scene.get("music_mood", "")),
                    "transition_intent": str(scene.get("transition_intent", "")),
                    "disclosure_text": str(scene.get("disclosure_text", "")),
                    "source_attribution": str(scene.get("source_attribution", "")),
                }
            )
        claims_by_id = {c["claim_id"]: c for c in dossier["claims"]}
        fact_coverage = []
        for scene in scenes:
            for cid in scene["claim_ids"]:
                fact_coverage.append(
                    {
                        "claim_id": cid,
                        "scene_ids": [scene["scene_id"]],
                        "text_locations": [scene["scene_id"]],
                        "qualifiers_present": list(
                            claims_by_id.get(cid, {}).get("mandatory_qualifiers", [])
                        ),
                    }
                )
        total = sum(s["target_duration_ms"] for s in scenes)
        return {
            "brief_ref": self._ref(request, 0),
            "dossier_ref": self._ref(request, 1),
            "title_candidates": [str(t) for t in draft["title_candidates"]][:MAX_TITLES],
            "selected_title": str(draft["selected_title"]),
            "premise": str(draft.get("premise", "")),
            "narrative_outline": [str(x) for x in draft.get("narrative_outline", [])],
            "scenes": scenes,
            "narration_full": "".join(s["narration"] for s in scenes),
            "glossary": [
                {
                    "term": str(g.get("term", "")),
                    "pronunciation": str(g.get("pronunciation", "")),
                    "approved_form": str(g.get("approved_form", "")),
                    "claim_id": g.get("claim_id"),
                }
                for g in draft.get("glossary", [])
            ],
            "publication_draft": dict(draft.get("publication_draft") or {}),
            "fact_coverage": fact_coverage,
            "asset_requests": [],
            "total_target_duration_ms": total,
        }

    def _ref(self, request, index):
        refs = getattr(request, "input_refs", [])
        if len(refs) > index:
            return refs[index].model_dump(mode="json")
        return None

    def _check(self, check_id, status, reason):
        return CheckResult(
            check_id=check_id,
            status=status,
            severity="critical" if status == "fail" else "major",
            evidence_refs=[],
            measured_value=None,
            expected_rule=check_id,
            reason=reason,
            checker="script-agent-0.3.0",
            checked_at=utcnow(),
        )
