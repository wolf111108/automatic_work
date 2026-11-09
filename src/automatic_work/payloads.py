"""Top-level WF payload contracts; nested semantic gates belong to stage adapters.

These models enforce every field in the L2 payload tables. A structurally valid
payload does not certify evidence, rights, media quality or publishing authority.
"""

from typing import Literal

from pydantic import model_validator

from .contracts import (
    ArtifactRef,
    BlobRef,
    CheckResult,
    Contract,
    GenerationRecord,
    JsonObject,
    NonNegativeInt,
    RightsRecord,
    SourceRecord,
    Timestamp,
    VersionRef,
)


class RunBrief(Contract):
    objective: str
    audience: str
    value_proposition: str
    account_ref: str
    platform: str
    language: str
    topic_constraints: JsonObject
    production_profile: JsonObject
    publish_window: JsonObject
    deadline_at: Timestamp
    publish_mode: Literal["dry_run", "authorized_api", "assisted"]
    capability_snapshot_ref: VersionRef
    budget: JsonObject
    resource_profile: JsonObject
    success_metrics: list[str]
    guardrails: list[str]
    experiment_ref: VersionRef | None
    memory_selection: list[JsonObject]
    stop_conditions: list[str]


class ResearchBundle(Contract):
    brief_ref: ArtifactRef
    candidates: list[JsonObject]
    selected_candidate_id: str
    sources: list[SourceRecord]
    claims_to_check: list[JsonObject]
    rejected_candidates: list[JsonObject]
    collection_log_ref: BlobRef
    freshness_summary: JsonObject


class VerifiedDossier(Contract):
    research_ref: ArtifactRef
    brief_ref: ArtifactRef
    claims: list[JsonObject]
    sources: list[SourceRecord]
    approved_claim_ids: list[str]
    excluded_claim_ids: list[str]
    central_thesis: str
    risk_level: Literal["low", "elevated", "high"]
    valid_until: Timestamp
    recheck_triggers: list[str]
    review_checks: list[CheckResult]


class ScriptPackage(Contract):
    brief_ref: ArtifactRef
    dossier_ref: ArtifactRef
    title_candidates: list[str]
    selected_title: str
    premise: str
    narrative_outline: list[str]
    scenes: list[JsonObject]
    narration_full: str
    glossary: list[JsonObject]
    publication_draft: JsonObject
    fact_coverage: list[JsonObject]
    asset_requests: list[JsonObject]
    total_target_duration_ms: NonNegativeInt


class VisualBundle(Contract):
    script_ref: ArtifactRef
    brief_ref: ArtifactRef
    assets: list[JsonObject]
    scene_coverage: list[JsonObject]
    rights_records: list[RightsRecord]
    generation_records: list[GenerationRecord]
    preview_refs: list[BlobRef]
    checks: list[CheckResult]


class AudioBundle(Contract):
    script_ref: ArtifactRef
    brief_ref: ArtifactRef
    voice_segments: list[JsonObject]
    alignment: list[JsonObject]
    subtitle_ref: BlobRef
    music_mode: Literal["embedded", "platform_attached", "none"]
    music_cues: list[JsonObject]
    sound_effects: list[JsonObject]
    rights_records: list[RightsRecord]
    pronunciation_report: list[JsonObject]
    timing_revision_requests: list[JsonObject]
    no_music_reason: str | None
    checks: list[CheckResult]

    @model_validator(mode="after")
    def music_reason(self):
        if self.music_mode == "none" and not self.no_music_reason:
            raise ValueError("no_music_reason is required for music_mode=none")
        return self


class RenderPackage(Contract):
    script_ref: ArtifactRef
    visual_ref: ArtifactRef
    audio_ref: ArtifactRef
    brief_ref: ArtifactRef
    timeline_ref: BlobRef
    master_video_ref: BlobRef
    cover_ref: BlobRef
    subtitles_ref: BlobRef
    publication_metadata_ref: BlobRef
    technical_profile: JsonObject
    audio_measurement: JsonObject
    source_asset_refs: list[BlobRef]
    rights_ids: list[str]
    aigc_inventory: list[JsonObject]
    render_provenance: JsonObject
    technical_checks: list[CheckResult]


class ReleaseDecision(Contract):
    decision: Literal["pass", "needs_revision", "reject", "blocked"]
    release_id: str
    binding: JsonObject
    checks: list[CheckResult]
    findings: list[JsonObject]
    reviewer: JsonObject
    approved_at: Timestamp | None
    valid_until: Timestamp
    allowed_publish_mode: Literal["dry_run", "authorized_api", "assisted"]
    change_requests: list[JsonObject]
    decision_reason: str


class PublishReceipt(Contract):
    release_ref: ArtifactRef
    render_ref: ArtifactRef
    brief_ref: ArtifactRef
    intent_id: str
    idempotency_key: str
    account_ref: str
    capability_snapshot_ref: VersionRef
    mode: Literal["dry_run", "authorized_api", "assisted"]
    status: Literal[
        "staged",
        "uploading",
        "submitted",
        "under_review",
        "published",
        "rejected",
        "unknown",
        "blocked",
        "cancelled",
        "removed",
    ]
    platform_item_id: str | None
    upload_id: str | None
    platform_url: str | None
    submitted_at: Timestamp | None
    published_at: Timestamp | None
    last_checked_at: Timestamp | None
    request_digest: str | None
    response_ref: BlobRef | None
    aigc_declaration_result: JsonObject
    reconciliation: JsonObject
    error_code: str | None
    error_message: str | None

    @model_validator(mode="after")
    def truthful_status(self):
        if self.mode == "dry_run" and (
            self.status != "staged"
            or self.published_at is not None
            or self.platform_item_id is not None
            or self.platform_url is not None
        ):
            raise ValueError("dry_run can only be staged without a real platform identity")
        if self.status == "published" and (
            self.published_at is None or self.platform_item_id is None
        ):
            raise ValueError("published requires observed platform identity and time")
        return self


class PerformanceReport(Contract):
    report_scope: Literal["content", "cohort", "operations"]
    receipt_refs: list[ArtifactRef]
    content_refs: list[ArtifactRef]
    as_of: Timestamp
    generated_at: Timestamp
    observation_window: JsonObject
    metric_dictionary_ref: VersionRef
    raw_snapshot_refs: list[BlobRef]
    normalized_table_refs: list[BlobRef]
    data_quality: JsonObject
    metrics: list[JsonObject]
    cohort_definition: JsonObject
    comparisons: list[JsonObject]
    experiment_result: JsonObject | None
    conclusions: list[JsonObject]
    cost_summary: JsonObject
    human_summary_ref: BlobRef


class LearningProposal(Contract):
    report_refs: list[ArtifactRef]
    incident_refs: list[BlobRef]
    base_memory_snapshot_ref: VersionRef
    base_strategy_ref: VersionRef
    proposed_changes: list[JsonObject]
    strategy_changes: list[JsonObject]
    conflicts: list[JsonObject]
    validation_plan: JsonObject
    activation_request: JsonObject
    rollback_plan: JsonObject
    proposal_status: Literal["proposed", "withdrawn"]


class ArchiveRecord(Contract):
    operation: Literal["archive", "retention_review", "restore_test", "purge"]
    trigger_ref: str
    input_artifact_refs: list[ArtifactRef]
    manifest_ref: BlobRef
    archived_objects: list[JsonObject]
    retained_objects: list[JsonObject]
    deletion_candidates: list[JsonObject]
    deleted_objects: list[JsonObject]
    restore_test: JsonObject | None
    missing_or_corrupt: list[JsonObject]
    retention_policy_ref: VersionRef
    completed_at: Timestamp
    next_review_at: Timestamp


PAYLOAD_MODELS = {
    model.__name__: model
    for model in (
        RunBrief,
        ResearchBundle,
        VerifiedDossier,
        ScriptPackage,
        VisualBundle,
        AudioBundle,
        RenderPackage,
        ReleaseDecision,
        PublishReceipt,
        PerformanceReport,
        LearningProposal,
        ArchiveRecord,
    )
}
