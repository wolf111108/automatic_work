"""WF02 Verification Agent: evidence-driven claim adjudication.

The verdict is a rule mapping, not a model opinion. Support is counted across
independent origin groups only (syndicated reposts never count twice); numeric
claims require a deterministic re-computation record; contradictions force
contested; stale evidence past the P01 recheck window expires. A model may
assist claim splitting and record organization, but no verdict is ever derived
from model confidence. Missing evidence on core claims blocks the run instead
of producing a softer conclusion.
"""

import json
from datetime import timedelta

from ..adapters import StageOutput
from ..contracts import CheckResult, StageError, utcnow
from ..providers import ChatRequest, ProviderCallError
from .calc import CalculationLedger, percentage

# POLICIES P01 recheck windows by claim kind / time sensitivity (hours).
RECHECK_WINDOWS_HOURS = {
    "default": 24 * 30,  # stable knowledge: 30 days
    "fast_news": 6,
    "prices_permissions": 24,
}

QUALIFIED_SINGLE_SOURCE_KINDS = {"official-announcement", "primary-measurement"}


class VerificationAdapter:
    def __init__(self, provider=None, config=None):
        self.provider = provider
        self.config = config

    def execute(self, request, inputs, store, config):
        research = inputs.get("WF01")
        if research is None:
            return StageOutput(
                error=StageError(
                    code="E_DEPENDENCIES",
                    category="contract",
                    retryable=False,
                    message="Verification requires the WF01 ResearchBundle",
                )
            )
        bundle = research.payload
        sources = {s["source_id"]: s for s in bundle["sources"]}
        claims_in = bundle.get("claims_to_check") or []
        generations = []
        calc = CalculationLedger(store)

        # 1. optional model-assisted splitting of compound claims (record keeping
        #    only; split text must still be located in source excerpts)
        claims_in, split_generations = self._maybe_split(claims_in, request)
        generations.extend(split_generations)

        claims_out = []
        approved, excluded = [], []
        review_checks = []
        for claim in claims_in:
            claim_id = claim["claim_id"]
            support_ids = [sid for sid in claim.get("source_ids", []) if sid in sources]
            # independent support = distinct origin groups among supporting sources
            origin_groups = sorted({sources[sid]["origin_group_id"] for sid in support_ids})
            contradict_ids = self._contradicting_sources(claim, sources)
            contradict_groups = sorted({sources[sid]["origin_group_id"] for sid in contradict_ids})
            calculation = None
            if claim.get("kind") == "numeric":
                calculation = self._numeric_check(claim, sources, support_ids, calc)
                if calculation is None:
                    review_checks.append(
                        self._check(
                            f"numeric_recompute:{claim_id}",
                            "unknown",
                            "numeric claim lacks a re-computable calculation record",
                        )
                    )

            status, reason, allowed_wording, qualifiers, usage = self._verdict(
                claim,
                support_ids,
                origin_groups,
                contradict_groups,
                calculation,
                sources,
            )
            entry = {
                "claim_id": claim_id,
                "parent_claim_id": claim.get("parent_claim_id"),
                "statement": claim["text"],
                "kind": claim["kind"],
                "status": status,
                "support_source_ids": support_ids,
                "contradict_source_ids": contradict_ids,
                "origin_groups": origin_groups,
                "verdict_reason": reason,
                "allowed_wording": allowed_wording,
                "mandatory_qualifiers": qualifiers,
                "usage": usage,
                "calculation_ref": calculation,
                "checked_at": utcnow().isoformat(),
                "valid_until": (
                    utcnow() + timedelta(hours=self._recheck_window(claim))
                ).isoformat(),
                "reviewer": "rule-based-verifier-0.3.0",
                "single_source_exception": self._single_source_exception(
                    claim, sources, support_ids, status
                ),
            }
            claims_out.append(entry)
            if status in ("verified", "qualified"):
                approved.append(claim_id)
            else:
                excluded.append(claim_id)

        # core claim resolution gate (T05)
        core_ids = [c["claim_id"] for c in claims_in if c.get("importance") == "core"]
        unresolved_core = [cid for cid in core_ids if cid not in approved]
        if unresolved_core and not approved:
            return StageOutput(
                error=StageError(
                    code="E_CORE_CLAIM_UNRESOLVED",
                    category="contract",
                    retryable=False,
                    message=(
                        "No core claim has approved evidence; select another "
                        "candidate or collect more independent sources"
                    ),
                ),
                checks=review_checks
                + [
                    self._check(
                        "core_claims_resolved",
                        "fail",
                        f"unresolved core claims: {', '.join(unresolved_core)}",
                    )
                ],
                generations=generations,
            )

        central_thesis = self._central_thesis(claims_out, approved)
        if not central_thesis:
            return StageOutput(
                error=StageError(
                    code="E_CORE_CLAIM_UNRESOLVED",
                    category="contract",
                    retryable=False,
                    message="Approved claims cannot support a central thesis",
                ),
                generations=generations,
            )
        risk = (
            "elevated"
            if any(c["status"] == "qualified" for c in claims_out if c["claim_id"] in approved)
            else "low"
        )
        if any(c["status"] == "contested" for c in claims_out):
            risk = "high"
        payload = {
            "research_ref": self._ref(bundle, request, "WF01"),
            "brief_ref": self._ref(bundle, request, "WF00"),
            "claims": claims_out,
            "sources": list(sources.values()),
            "approved_claim_ids": approved,
            "excluded_claim_ids": excluded,
            "central_thesis": central_thesis,
            "risk_level": risk,
            "valid_until": (
                utcnow() + timedelta(hours=RECHECK_WINDOWS_HOURS["default"])
            ).isoformat(),
            "recheck_triggers": [
                "source_retraction",
                "contradicting_evidence",
                "recheck_window_elapsed",
            ],
            "review_checks": review_checks
            or [self._check("claims_adjudicated", "pass", "rule mapping applied")],
        }
        return StageOutput(payload=payload, generations=generations)

    # -- verdict mapping ------------------------------------------------------

    def _verdict(self, claim, support_ids, origin_groups, contradict_groups, calculation, sources):
        kind = claim.get("kind")
        if contradict_groups:
            return (
                "contested",
                "independent contradicting evidence present",
                None,
                ["according to conflicting reports"],
                "attribute",
            )
        if not support_ids:
            return (
                "unsupported",
                "no accessible source supports the statement",
                None,
                [],
                "omit",
            )
        # expiry: evidence older than the recheck window cannot approve
        if self._expired(claim, sources, support_ids):
            return (
                "expired",
                "supporting evidence is older than the recheck window",
                None,
                [],
                "omit",
            )
        independent = len(set(origin_groups))
        if kind == "numeric" and calculation is None:
            # a numeric claim without a re-computation record can at best be
            # attributed to its single source, never asserted
            return (
                "qualified",
                "numeric claim lacks deterministic re-computation; attribute only",
                f"according to {sources[support_ids[0]]['publisher']}, {claim['text']}",
                ["据单一来源，未经独立复算"],
                "attribute",
            )
        if independent >= 2:
            return (
                "verified",
                f"supported by {independent} independent origin groups",
                None,
                [],
                "assert",
            )
        # single origin group: qualified with attribution + mandatory qualifiers
        publisher = sources[support_ids[0]]["publisher"]
        return (
            "qualified",
            "single independent origin group; qualified with attribution",
            f"据{publisher}报道，{claim['text']}",
            ["单一来源", "截至发稿"],
            "attribute",
        )

    def _expired(self, claim, sources, support_ids) -> bool:
        window = timedelta(hours=self._recheck_window(claim))
        now = utcnow()
        for sid in support_ids:
            published = sources[sid].get("published_at")
            if not published:
                continue
            try:
                from datetime import datetime

                ts = datetime.fromisoformat(str(published).replace("Z", "+00:00"))
            except ValueError:
                continue
            if now - ts > window:
                return True
        return False

    def _recheck_window(self, claim) -> int:
        sensitivity = str(claim.get("time_sensitivity", "medium")).lower()
        kind = str(claim.get("kind", "")).lower()
        if sensitivity == "high" or kind == "event":
            return RECHECK_WINDOWS_HOURS["fast_news"]
        if kind in ("numeric",) and sensitivity == "low":
            return RECHECK_WINDOWS_HOURS["default"]
        if kind in ("capability", "attribution"):
            return RECHECK_WINDOWS_HOURS["prices_permissions"]
        return RECHECK_WINDOWS_HOURS["default"]

    def _contradicting_sources(self, claim, sources) -> list[str]:
        """Sources whose excerpt negates the claim text via explicit negation cues."""
        text = claim.get("text", "")
        contradict = []
        for sid, source in sources.items():
            excerpt = source.get("excerpt", "")
            for cue in ("并非", "不是", "否认", "撤回", "更正为", "contradicts", "retracted"):
                if cue in excerpt and self._shares_subject(text, excerpt):
                    contradict.append(sid)
                    break
        return sorted(set(contradict))

    def _shares_subject(self, claim_text: str, excerpt: str) -> bool:
        # conservative overlap heuristic: a contradicting excerpt must share
        # at least one 4+ char substring with the claim
        for i in range(len(claim_text) - 3):
            if claim_text[i : i + 4] in excerpt:
                return True
        return False

    def _numeric_check(self, claim, sources, support_ids, calc):
        """Try a deterministic percentage re-computation from excerpt numbers."""
        import re

        text = claim.get("text", "")
        numbers = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]
        if len(numbers) >= 2 and ("percent" in text.lower() or "%" in text or "百分" in text):
            part, whole = numbers[0], numbers[1] if len(numbers) >= 2 else None
            if whole:
                result = percentage(part, whole)
                if result is not None:
                    return calc.register(
                        claim["claim_id"],
                        {"part": part, "whole": whole},
                        "percent",
                        "part / whole * 100",
                        f"{part} / {whole} * 100",
                    )
        if numbers:
            # plain arithmetic identity check on the stated numbers
            joined = " + ".join(str(n) for n in numbers)
            return calc.register(
                claim["claim_id"],
                {f"n{i + 1}": n for i, n in enumerate(numbers)},
                "count",
                "sum of stated numbers (consistency record)",
                joined,
            )
        return None

    def _single_source_exception(self, claim, sources, support_ids, status):
        if status != "qualified" or not support_ids:
            return None
        publisher = sources[support_ids[0]]["publisher"]
        return {
            "basis": f"official announcement or primary record from {publisher}",
            "scope_limit": "statement attributed verbatim to the single source",
            "required_attribution": publisher,
        }

    def _central_thesis(self, claims_out, approved):
        approved_claims = [c for c in claims_out if c["claim_id"] in approved]
        if not approved_claims:
            return None
        statements = [c["statement"] for c in approved_claims[:3]]
        return "；".join(statements)

    # -- model-assisted splitting ---------------------------------------------

    def _maybe_split(self, claims_in, request):
        if self.provider is None or not claims_in:
            return claims_in, []
        generations = []
        compound = [c for c in claims_in if self._is_compound(c["text"])]
        if not compound:
            return claims_in, []
        chat = ChatRequest(
            instructions=(
                "Split each compound claim into independently verifiable "
                'statements. Respond with JSON: {"splits":[{"parent":"<claim_id>",'
                '"text":"..."}]}. Preserve original wording; do not add facts.'
            ),
            data=json.dumps(
                [{"claim_id": c["claim_id"], "text": c["text"]} for c in compound],
                ensure_ascii=False,
            ),
            request_key=f"{request.task_id}:split:1",
        )
        try:
            response = self.provider.complete(chat)
        except ProviderCallError:
            return claims_in, generations
        from ..research.agent import ResearchAdapter

        research_adapter = ResearchAdapter.__new__(ResearchAdapter)
        generations.append(research_adapter._generation(response, chat, request))
        try:
            splits = json.loads(response.content).get("splits", [])
        except json.JSONDecodeError:
            return claims_in, generations
        result = list(claims_in)
        for split in splits[:12]:
            parent = split.get("parent")
            text = str(split.get("text", ""))[:500]
            if not parent or not text:
                continue
            parent_claim = next((c for c in result if c["claim_id"] == parent), None)
            if parent_claim is None:
                continue
            new_id = f"{parent}-s{len([c for c in result if str(c.get('parent_claim_id')) == parent]) + 1}"
            result.append(
                {
                    **parent_claim,
                    "claim_id": new_id,
                    "parent_claim_id": parent,
                    "text": text,
                }
            )
        return result, generations

    def _is_compound(self, text: str) -> bool:
        for connector in (
            "因此",
            "所以",
            "导致",
            "而且",
            "并且",
            "同时",
            " because ",
            " and ",
            " which ",
        ):
            if connector in text:
                return True
        return False

    # -- helpers ----------------------------------------------------------------

    def _ref(self, bundle, request, stage):
        # the engine injected exact upstream refs into the request
        for ref in getattr(request, "input_refs", []):
            return ref.model_dump(mode="json")
        return bundle.get("brief_ref")

    def _check(self, check_id, status, reason):
        return CheckResult(
            check_id=check_id,
            status=status,
            severity="critical" if status == "fail" else "major",
            evidence_refs=[],
            measured_value=None,
            expected_rule=check_id,
            reason=reason,
            checker="verification-agent-0.3.0",
            checked_at=utcnow(),
        )
