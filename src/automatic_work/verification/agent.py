"""WF02 strict evidence-bound draft verification.

Whole-sentence source quotations, operator-registered provenance, explicit
single-source exceptions, bounded arithmetic, and all-core-claims gating.
No source-count-only verdict, model-confidence verdict, or invented reference.
This deliberately does not certify an arbitrary paraphrase or discover every
unseen counterexample; unsupported semantics remain blocked for review.
"""

import re
from datetime import datetime, timedelta
from decimal import Decimal

from ..adapters import StageOutput
from ..contracts import CheckResult, StageError, utcnow
from ..errors import WorkflowError
from ..evidence import located_quote, policy_for, reference_for
from ..storage import canonical_bytes
from .calc import CalculationLedger

RECHECK_WINDOWS_HOURS = {"default": 720, "fast_news": 6, "prices_permissions": 24}
NUMBER = r"\d+(?:\.\d+)?"
RATIO_PATTERNS = [
    rf"(?P<part>{NUMBER})\s+(?:out of|of)\s+(?P<whole>{NUMBER}).*?(?P<value>{NUMBER})\s*(?:percent|%)",
    rf"(?P<whole>{NUMBER})\s*(?:个样本|个|名|项|样本|人)?中\s*(?P<part>{NUMBER}).*?(?P<value>{NUMBER})\s*%",
    rf"(?P<part>{NUMBER})\s*/\s*(?P<whole>{NUMBER})\s*=\s*(?P<value>{NUMBER})\s*%",
]


def _time(value):
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            return None
        return ts
    except (ValueError, TypeError):
        return None


class VerificationAdapter:
    def __init__(self, provider=None, config=None):
        self.provider, self.config = provider, config

    def execute(self, request, inputs, store, config):
        if "WF01" not in inputs or "WF00" not in inputs:
            return self._blocked("E_DEPENDENCIES", "Verification requires research and brief")
        research_ref = reference_for(request, "ResearchBundle")
        brief_ref = reference_for(request, "RunBrief")
        bundle = inputs["WF01"].payload
        if bundle["brief_ref"] != brief_ref:
            return self._blocked("E_REF_MISMATCH", "Research refers to another brief")
        sources = {s["source_id"]: s for s in bundle.get("sources", [])}
        claims_in = bundle.get("claims_to_check", [])
        ids = [c.get("claim_id") for c in claims_in]
        if not claims_in or not all(ids) or len(set(ids)) != len(ids):
            return self._blocked(
                "E_CORE_CLAIM_UNRESOLVED", "Claims must be nonempty and uniquely identified"
            )
        claims, approved, excluded = [], [], []
        for claim in claims_in:
            entry = self._adjudicate(claim, sources, store)
            claims.append(entry)
            (approved if entry["status"] in ("verified", "qualified") else excluded).append(
                entry["claim_id"]
            )
        core = [c["claim_id"] for c in claims_in if c.get("importance") == "core"]
        unresolved = [cid for cid in core if cid not in approved]
        if not core or unresolved:
            report = store.blob(canonical_bytes({"claims": claims, "unresolved_core": unresolved}))
            out = self._blocked(
                "E_CORE_CLAIM_UNRESOLVED", "Every core claim must have admissible evidence"
            )
            out.error.evidence_ref = report
            return out
        used = [c for c in claims if c["claim_id"] in approved]
        checks = [
            self._check("core_claims_resolved", "pass", "all core claims admitted"),
            self._check(
                "evidence_bound", "pass", "whole-sentence quotations and registered provenance"
            ),
        ]
        return StageOutput(
            payload={
                "research_ref": research_ref,
                "brief_ref": brief_ref,
                "claims": claims,
                "sources": list(sources.values()),
                "approved_claim_ids": approved,
                "excluded_claim_ids": excluded,
                "central_thesis": "；".join(
                    c["allowed_wording"] for c in used if c["claim_id"] in core
                ),
                "risk_level": "elevated"
                if any(c["status"] == "qualified" for c in used)
                else "low",
                "valid_until": min(c["valid_until"] for c in used),
                "recheck_triggers": [
                    "source_retraction",
                    "contradicting_evidence",
                    "recheck_window_elapsed",
                ],
                "review_checks": checks,
            },
            checks=checks,
        )

    def _adjudicate(self, claim, sources, store):
        now = utcnow()
        statement = claim.get("text", "")
        kind = claim.get("kind", "background")
        status, reason = "unsupported", "No valid evidence mapping"
        evidence, contradict, policies = [], [], []
        links = claim.get("evidence", [])
        try:
            for link in links:
                source = sources.get(link.get("source_id"))
                if source is None:
                    continue
                bound = located_quote(statement, link, source, store)
                if bound:
                    evidence.append(bound)
                    policies.append(policy_for(self.config, source["canonical_url"]))
            # An explicit contradiction link is a reason to stop; it never proves a claim.
            for link in claim.get("contradictions", []):
                source = sources.get(link.get("source_id"))
                if source and located_quote(link.get("quote", ""), link, source, store):
                    contradict.append(source["source_id"])
        except (WorkflowError, ValueError, TypeError):
            evidence = []
        support = sorted({e["source_id"] for e in evidence})
        groups = sorted({p["origin_group_id"] for p in policies if p.get("origin_group_id")})
        primary = [p for p in policies if p.get("source_type") in ("primary", "research")]
        timestamps = [_time(sources[sid].get("retrieved_at")) for sid in support]
        window = timedelta(hours=self._recheck_window(claim))
        until = now + window
        if timestamps and all(t is not None for t in timestamps):
            until = min(t + window for t in timestamps)
        calculation = None
        numeric_ok, raw_number = True, False
        if (kind == "numeric" or re.search(r"\d", statement)) and evidence:
            numeric_ok, raw_number, calculation = self._numeric_check(claim, evidence, store)
        valid_links = (
            bool(evidence)
            and len(evidence) == len(links)
            and set(claim.get("source_ids", [])) == set(support)
        )
        exception = None
        if contradict:
            status, reason = "contested", "Located contradictory evidence requires review"
        elif not valid_links:
            status, reason = "unsupported", "Evidence is absent, clipped, unrelated or unlocated"
        elif not timestamps or any(t is None or t > now + timedelta(minutes=5) for t in timestamps):
            status, reason = "unsupported", "Evidence check time is unknown or invalid"
        elif until <= now:
            status, reason = "expired", "Evidence must be checked again"
        elif not numeric_ok:
            status, reason = (
                "contested",
                "Stated number disagrees with its operands or lacks required context",
            )
        elif (
            len(groups) >= 2
            and primary
            and len(policies) == len(evidence)
            and all(policies)
            and not raw_number
        ):
            status, reason = (
                "verified",
                "Matching located quotations with registered independent provenance",
            )
        else:
            for sid, policy in zip([e["source_id"] for e in evidence], policies):
                basis = policy.get("single_source_basis")
                allowed = policy.get("single_source_kinds", [])
                suitable = (
                    basis == "official-announcement" and kind in ("event", "attribution")
                ) or (basis == "primary-measurement" and kind == "numeric")
                if (
                    suitable
                    and kind in allowed
                    and policy.get("source_type") == "primary"
                    and policy.get("scope")
                ):
                    exception = {
                        "basis": basis,
                        "scope_limit": policy["scope"],
                        "required_attribution": sources[sid]["publisher"],
                    }
                    status, reason = (
                        "qualified",
                        "Registered single-source exception; attribution only",
                    )
                    break
            else:
                status, reason = (
                    "unsupported",
                    "No admissible primary/independent evidence or registered exception",
                )
        qualifiers = ["单一来源", "仅转述原始记录"] if status == "qualified" else []
        wording = statement if status == "verified" else None
        if status == "qualified":
            wording = (
                f"据{exception['required_attribution']}，{statement}（单一来源，仅转述原始记录）"
            )
        return {
            "claim_id": claim["claim_id"],
            "parent_claim_id": claim.get("parent_claim_id"),
            "statement": statement,
            "kind": kind,
            "importance": claim.get("importance", "supporting"),
            "status": status,
            "support_source_ids": support,
            "contradict_source_ids": contradict,
            "origin_groups": groups,
            "verdict_reason": reason,
            "allowed_wording": wording,
            "mandatory_qualifiers": qualifiers,
            "usage": "assert"
            if status == "verified"
            else "attribute"
            if status == "qualified"
            else "omit",
            "calculation_ref": calculation,
            "checked_at": now.isoformat(),
            "valid_until": until.isoformat(),
            "reviewer": "evidence-bound-verifier-0.3.1",
            "single_source_exception": exception,
            "evidence": evidence,
        }

    def _numeric_check(self, claim, evidence, store):
        text = claim["text"]
        for pattern in RATIO_PATTERNS:
            match = re.search(pattern, text, flags=re.I)
            if not match:
                continue
            part, whole, expected = (Decimal(match[k]) for k in ("part", "whole", "value"))
            if whole <= 0 or part < 0 or part > whole:
                return False, False, None
            actual = part / whole * 100
            # Tolerance is determined by the displayed precision, not an arbitrary loose epsilon.
            tolerance = Decimal("0.5") * Decimal(10) ** expected.as_tuple().exponent
            record = CalculationLedger(store).register(
                claim["claim_id"],
                {"part": str(part), "whole": str(whole)},
                "percent",
                "part / whole * 100",
                f"{part} / {whole} * 100",
                claimed_value=str(expected),
                matches=abs(actual - expected) <= tolerance,
                source_evidence=evidence,
                context=claim.get("context", ""),
            )
            return abs(actual - expected) <= tolerance, False, record
        # A copied number is a source observation, not an independent recomputation.
        numbers = re.findall(NUMBER, text)
        if not numbers or not str(claim.get("context", "")).strip():
            return False, True, None
        ref = store.blob(
            canonical_bytes(
                {
                    "claim_id": claim["claim_id"],
                    "mode": "reported_number",
                    "values": numbers,
                    "unit_and_time_context": claim["context"],
                    "statement": text,
                    "source_evidence": evidence,
                    "independent_recalculation": False,
                }
            )
        )
        return True, True, ref.model_dump(mode="json")

    def _recheck_window(self, claim):
        if claim.get("time_sensitivity") == "high" or claim.get("kind") == "event":
            return RECHECK_WINDOWS_HOURS["fast_news"]
        if claim.get("kind") in ("capability", "attribution"):
            return RECHECK_WINDOWS_HOURS["prices_permissions"]
        return RECHECK_WINDOWS_HOURS["default"]

    def _ref(self, bundle, request, stage):
        return reference_for(request, {"WF00": "RunBrief", "WF01": "ResearchBundle"}[stage])

    def _blocked(self, code, message):
        return StageOutput(
            error=StageError(code=code, category="contract", retryable=False, message=message)
        )

    def _check(self, check_id, status, reason):
        return CheckResult(
            check_id=check_id,
            status=status,
            severity="critical",
            evidence_refs=[],
            measured_value=None,
            expected_rule=check_id,
            reason=reason,
            checker="verification-agent-0.3.1",
            checked_at=utcnow(),
        )
