"""Executable common contracts corresponding to protocols/CONTRACTS.md."""

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    model_validator,
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


Timestamp = Annotated[AwareDatetime, AfterValidator(utc)]
Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
PositiveInt = Annotated[StrictInt, Field(ge=1)]
NonNegativeInt = Annotated[StrictInt, Field(ge=0)]
SchemaVersion = Annotated[str, Field(pattern=r"^1\.[0-9]+\.[0-9]+$")]
StageId = Annotated[str, Field(pattern=r"^WF(0[0-9]|1[01])$")]
Classification = Literal["public", "internal", "restricted"]
JsonObject = dict[str, Any]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Money(Contract):
    currency: Literal["CNY"] = "CNY"
    amount_minor: NonNegativeInt


class VersionRef(Contract):
    id: str
    version: str
    digest: Digest
    uri: str


class ArtifactRef(Contract):
    artifact_id: Identifier
    artifact_type: str
    revision: PositiveInt
    schema_version: SchemaVersion
    uri: str
    sha256: Digest


class BlobRef(Contract):
    blob_id: Identifier
    uri: str
    sha256: Digest
    bytes: NonNegativeInt
    media_type: str
    created_at: Timestamp
    access_class: Classification
    retention_class: str
    rights_ref: str | None


class Producer(Contract):
    role: str
    agent_id: str
    implementation_version: str


class Validation(Contract):
    schema_valid: StrictBool
    checked_at: Timestamp
    validator_version: str
    report_ref: BlobRef | None


class CheckResult(Contract):
    check_id: str
    status: Literal["pass", "fail", "unknown", "not_applicable"]
    severity: Literal["critical", "major", "minor"]
    evidence_refs: list[BlobRef | ArtifactRef]
    measured_value: Any | None
    expected_rule: str
    reason: str
    checker: str
    checked_at: Timestamp


class ArtifactEnvelope(Contract):
    schema_version: SchemaVersion = "1.1.0"
    artifact_type: str
    artifact_id: Identifier
    revision: PositiveInt
    run_id: Identifier
    content_id: Identifier | None
    stage_id: StageId
    created_at: Timestamp
    producer: Producer
    input_refs: list[ArtifactRef]
    policy_bundle_ref: VersionRef
    strategy_ref: VersionRef
    memory_snapshot_ref: VersionRef
    skill_refs: list[VersionRef]
    payload: JsonObject
    attachments: list[BlobRef]
    validation: Validation
    data_classification: Classification
    audit_refs: list[BlobRef]

    @model_validator(mode="after")
    def validate_payload(self):
        from .payloads import PAYLOAD_MODELS
        from .stages import STAGES

        if STAGES[self.stage_id].artifact_type != self.artifact_type:
            raise ValueError("artifact_type does not belong to stage_id")
        PAYLOAD_MODELS[self.artifact_type].model_validate(self.payload)
        expected_refs = {
            "brief_ref": "RunBrief",
            "research_ref": "ResearchBundle",
            "dossier_ref": "VerifiedDossier",
            "script_ref": "ScriptPackage",
            "visual_ref": "VisualBundle",
            "audio_ref": "AudioBundle",
            "render_ref": "RenderPackage",
            "release_ref": "ReleaseDecision",
        }
        for field, kind in expected_refs.items():
            if field in self.payload and self.payload[field].get("artifact_type") != kind:
                raise ValueError(f"{field} must reference {kind}")
            if field in self.payload:
                ref = ArtifactRef.model_validate(self.payload[field])
                if ref not in self.input_refs:
                    raise ValueError(f"{field} must be an exact registered input reference")
        return self


class TaskRequest(Contract):
    request_version: SchemaVersion = "1.0.0"
    task_id: Identifier
    run_id: Identifier
    content_id: Identifier | None
    stage_id: StageId
    input_refs: list[ArtifactRef]
    policy_bundle_ref: VersionRef
    strategy_ref: VersionRef
    memory_snapshot_ref: VersionRef
    capability_snapshot_ref: VersionRef
    idempotency_key: str
    attempt: PositiveInt
    max_attempts: PositiveInt
    deadline_at: Timestamp
    budget_reservation_id: str | None
    max_cost: Money
    allowed_side_effects: list[str]
    output_namespace: str

    @model_validator(mode="after")
    def attempt_bound(self):
        if self.attempt > self.max_attempts:
            raise ValueError("attempt exceeds max_attempts")
        return self


class StageError(Contract):
    code: str
    category: Literal["contract", "capability", "integrity", "runtime", "budget"]
    retryable: StrictBool
    message: str
    evidence_ref: BlobRef | None = None


class SideEffect(Contract):
    kind: str
    provider: str
    request_key: str
    external_id: str | None
    state: Literal["confirmed", "unknown", "failed"]
    observed_at: Timestamp


class StageResult(Contract):
    task_id: Identifier
    run_id: Identifier
    stage_id: StageId
    attempt: PositiveInt
    result_status: Literal[
        "succeeded", "waiting", "blocked", "needs_revision", "failed", "cancelled"
    ]
    output_refs: list[ArtifactRef]
    checks: list[CheckResult]
    cost: Money | None
    cost_status: Literal["estimated", "confirmed", "unknown"]
    side_effects: list[SideEffect]
    error: StageError | None
    next_action: Literal[
        "continue", "retry", "reconcile", "revise_upstream", "await_capability", "stop", "escalate"
    ]
    completed_at: Timestamp | None
    resume_after: Timestamp | None = None
    external_job_ref: str | None = None
    deadline_at: Timestamp | None = None

    @model_validator(mode="after")
    def consistent_result(self):
        if self.result_status == "succeeded":
            if not self.output_refs or not self.checks or self.error or self.completed_at is None:
                raise ValueError("success requires outputs, completion and no error")
            if any(c.status != "pass" for c in self.checks if c.severity != "minor"):
                raise ValueError("hard checks must pass; exceptions need a future policy adapter")
        if self.result_status == "waiting" and (
            self.resume_after is None or self.external_job_ref is None or self.deadline_at is None
        ):
            raise ValueError("waiting requires resume_after, external_job_ref and deadline_at")
        if self.cost_status == "unknown" and self.cost is not None:
            raise ValueError("unknown cost must not be settled as zero")
        if any(s.state == "unknown" for s in self.side_effects) and self.next_action != "reconcile":
            raise ValueError("unknown side effect requires reconciliation")
        return self


class SourceRecord(Contract):
    source_id: str
    canonical_url: str
    publisher: str
    source_type: Literal["primary", "research", "report", "repost", "user_content"]
    retrieved_at: Timestamp
    published_at: Timestamp | None
    event_at: Timestamp | None
    origin_group_id: str
    snapshot_ref: BlobRef | None
    extracted_text_ref: BlobRef | None = None
    snapshot_limit_reason: str | None
    locator: str
    excerpt: str
    content_digest: Digest
    access_basis: str
    rights_ref: str | None


class RightsRecord(Contract):
    rights_id: str
    asset_id: str
    rights_holder: str
    basis: Literal["owned", "licensed", "public_domain", "provider_terms"]
    proof_ref: BlobRef
    allowed_platforms: list[str]
    commercial_use: StrictBool
    derivative_use: StrictBool
    attribution_text: str | None
    valid_from: Timestamp
    valid_until: Timestamp | None
    territory: list[str]
    restrictions: list[str]
    verified_at: Timestamp
    verifier: str


class GenerationRecord(Contract):
    provider: str
    model_or_tool: str
    version: str
    template_ref: VersionRef | None
    prompt_ref: BlobRef | None
    prompt_digest: Digest
    parameters: JsonObject
    seed: int | None
    provider_job_id: str | None
    generated_at: Timestamp
    input_asset_refs: list[BlobRef]
    usage_cost: Money | None
    cost_status: Literal["estimated", "confirmed", "unknown"]
    terms_ref: VersionRef
