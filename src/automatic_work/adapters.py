"""Provider ports and explicitly offline sample implementations.

Real research, verification, media, publishing and governance are deliberately
unconfigured. A missing integration returns blocked, never fabricated success.
"""

from dataclasses import dataclass, field
from typing import Protocol

from .contracts import (
    ArtifactEnvelope,
    CheckResult,
    GenerationRecord,
    SideEffect,
    StageError,
    TaskRequest,
    utcnow,
)
from .storage import ObjectStore, canonical_bytes


@dataclass
class StageOutput:
    payload: dict | None = None
    checks: list[CheckResult] = field(default_factory=list)
    error: StageError | None = None
    # Draft mode: billable model usage and external effects reported by the adapter.
    generations: list[GenerationRecord] = field(default_factory=list)
    side_effects: list[SideEffect] = field(default_factory=list)
    # A paid adapter that timed out without knowing the provider outcome must set
    # this; the engine keeps the reservation occupied and records unknown state.
    cost_unknown: bool = False


class StageAdapter(Protocol):
    def execute(
        self,
        request: TaskRequest,
        inputs: dict[str, ArtifactEnvelope],
        store: ObjectStore,
        config: dict,
    ) -> StageOutput: ...


class UnconfiguredAdapter:
    def execute(self, request, inputs, store, config):
        return StageOutput(
            error=StageError(
                code="E_CAPABILITY_UNCONFIGURED",
                category="capability",
                retryable=False,
                message=f"{request.stage_id} has no configured provider or business validator",
            )
        )


class OfflinePlanner:
    def execute(self, request, inputs, store, config):
        if request.allowed_side_effects or request.max_cost.amount_minor != 0:
            return StageOutput(
                error=StageError(
                    code="E_OFFLINE_ONLY",
                    category="capability",
                    retryable=False,
                    message="Offline planner does not authorize side effects",
                )
            )
        now = utcnow().isoformat()
        deadline = request.deadline_at.isoformat()
        return StageOutput(
            payload={
                "objective": config["objective"],
                "audience": "本地骨架开发者",
                "value_proposition": "验证契约、交接与阻塞行为，不生成真实发布内容",
                "account_ref": "offline-fixture",
                "platform": "douyin",
                "language": "zh-CN",
                "topic_constraints": {
                    "include": ["离线协议演练"],
                    "exclude": ["真实发布", "付费生成"],
                },
                "production_profile": {
                    "duration_min_s": 15,
                    "duration_max_s": 60,
                    "width": 1080,
                    "height": 1920,
                    "fps_num": 30,
                    "fps_den": 1,
                    "format": "mp4",
                    "audio_sample_rate": 48000,
                },
                "publish_window": {
                    "earliest_at": now,
                    "latest_at": deadline,
                    "timezone": "Asia/Shanghai",
                },
                "deadline_at": deadline,
                "publish_mode": "dry_run",
                "capability_snapshot_ref": request.capability_snapshot_ref.model_dump(mode="json"),
                "budget": {
                    "content_limit": {"currency": "CNY", "amount_minor": 0},
                    "daily_limit": {"currency": "CNY", "amount_minor": 0},
                    "approval_ref": request.strategy_ref.model_dump(mode="json"),
                },
                "resource_profile": {"heavy_concurrency": 1, "api_concurrency": 1},
                "success_metrics": ["contract_valid", "no_external_side_effects"],
                "guardrails": ["fixture_only", "stop_on_missing_capability"],
                "experiment_ref": None,
                "memory_selection": [],
                "stop_conditions": [
                    "evidence_unknown",
                    "rights_unknown",
                    "budget_expired",
                    "permission_expired",
                    "side_effect_unknown",
                ],
            }
        )


class OfflineResearch:
    def execute(self, request, inputs, store, config):
        # A source-free candidate is intentionally blocked at the verification boundary.
        # It demonstrates a valid collection result, not a verified factual dossier.
        log = store.blob(
            canonical_bytes(
                {
                    "fixture": True,
                    "queries": [],
                    "network_requests": 0,
                    "known_gaps": ["No real evidence source is connected"],
                }
            )
        )
        return StageOutput(
            payload={
                "brief_ref": request.input_refs[0].model_dump(mode="json"),
                "candidates": [
                    {
                        "candidate_id": "offline-candidate",
                        "title": config["objective"],
                        "angle": "离线流程样例",
                        "audience_value": "检查阶段交接",
                        "source_ids": [],
                        "duplicate_check": "fixture_only",
                        "risk_flags": ["no_evidence"],
                        "estimated_cost": {"currency": "CNY", "amount_minor": 0},
                        "selection_reason": "Explicit fixture selected for infrastructure testing",
                    }
                ],
                "selected_candidate_id": "offline-candidate",
                "sources": [],
                "claims_to_check": [],
                "rejected_candidates": [],
                "collection_log_ref": log.model_dump(mode="json"),
                "freshness_summary": {
                    "last_collected_at": utcnow().isoformat(),
                    "oldest_core_source_at": None,
                    "known_gaps": ["fixture_has_no_sources"],
                },
            }
        )


def offline_adapters() -> dict[str, StageAdapter]:
    from .stages import STAGES

    return {
        **{stage: UnconfiguredAdapter() for stage in STAGES},
        "WF00": OfflinePlanner(),
        "WF01": OfflineResearch(),
    }


class DraftPlanner(OfflinePlanner):
    def execute(self, request, inputs, store, config):
        out = super().execute(request, inputs, store, config)
        if out.error:
            return out
        out.payload.update(
            {
                "audience": "中文技术内容读者",
                "value_proposition": config["objective"],
                "account_ref": "internal-draft-only",
                "success_metrics": ["grounded_script"],
                "topic_constraints": {
                    "include": [config.get("topic") or config["objective"]],
                    "exclude": [],
                },
                "guardrails": ["no_publishing", "evidence_bound_text", "bounded_cost"],
            }
        )
        out.payload["budget"]["content_limit"]["amount_minor"] = config["content_budget_minor"]
        out.payload["budget"]["daily_limit"]["amount_minor"] = config["daily_budget_minor"]
        return out


def build_adapters(config, provider=None) -> dict[str, StageAdapter]:
    from .stages import STAGES

    if not config.is_draft:
        return offline_adapters()
    from .research.agent import ResearchAdapter
    from .scripting.agent import ScriptAdapter
    from .verification.agent import VerificationAdapter

    adapters = {stage: UnconfiguredAdapter() for stage in STAGES}
    adapters["WF00"] = DraftPlanner()
    adapters["WF01"] = (
        ResearchAdapter(provider, config) if config.research_mode == "real" else OfflineResearch()
    )
    if config.verification_mode == "real":
        adapters["WF02"] = VerificationAdapter(config=config)
    if config.script_mode == "real":
        adapters["WF03"] = ScriptAdapter(provider, config)
    return adapters
