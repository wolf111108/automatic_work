"""Minimal shared contract validation; WF payload validators remain unimplemented."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

STAGES = {
    "WF00": ("strategy", "RunBrief", ()),
    "WF01": ("research", "ResearchBundle", ("WF00",)),
    "WF02": ("verification", "VerifiedDossier", ("WF01",)),
    "WF03": ("script", "ScriptPackage", ("WF02",)),
    "WF04": ("visuals", "VisualBundle", ("WF03",)),
    "WF05": ("audio", "AudioBundle", ("WF03",)),
    "WF06": ("editing", "RenderPackage", ("WF03", "WF04", "WF05")),
    "WF07": ("quality", "ReleaseDecision", ("WF06",)),
    "WF08": ("publishing", "PublishReceipt", ("WF00", "WF06", "WF07")),
    "WF09": ("analytics", "PerformanceReport", ("WF08",)),
    "WF10": ("learning", "LearningProposal", ("WF09",)),
    # WF11 is event-triggered, never an unconditional dependency of the main path.
    "WF11": ("archive", "ArchiveRecord", ()),
}

class ContractError(ValueError):
    pass

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

def timestamp(value: Any, name: str) -> datetime:
    if not isinstance(value, str):
        raise ContractError(f"{name} must be an RFC3339 timestamp")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractError(f"{name} must be an RFC3339 timestamp") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ContractError(f"{name} must include a timezone")
    return result.astimezone(timezone.utc)

def require_string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{name} must be a nonempty string")
    return value

def version_ref(value: Any, name: str) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ContractError(f"{name} must be an object")
    return {key: require_string(value.get(key), f"{name}.{key}") for key in ("id", "version", "digest", "uri")}

def artifact_ref(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ContractError("artifact ref must be an object")
    for key in ("artifact_id", "artifact_type", "schema_version", "uri", "sha256"):
        require_string(value.get(key), key)
    if not re.fullmatch(r"[0-9a-f]{64}", value["sha256"]):
        raise ContractError("sha256 must be lowercase hex SHA-256")
    if type(value.get("revision")) is not int or value["revision"] < 1:
        raise ContractError("revision must be a positive integer")
    if not re.fullmatch(r"1\.\d+\.\d+", value["schema_version"]):
        raise ContractError("unsupported artifact schema major")
    return value

def run_spec(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ContractError("run spec must be an object")
    require_string(value.get("objective"), "objective")
    deadline = timestamp(value.get("deadline_at"), "deadline_at")
    if deadline <= datetime.now(timezone.utc):
        raise ContractError("deadline_at must be in the future")
    if value.get("mode") != "dry_run":
        raise ContractError("only dry_run is supported")
    for key in ("policy_bundle_ref", "strategy_ref", "memory_snapshot_ref", "capability_snapshot_ref"):
        version_ref(value.get(key), key)
    # Future providers require explicit permission and atomic budget reservation.
    cost = value.get("max_cost")
    if (not isinstance(cost, dict) or set(cost) != {"currency", "amount_minor"}
            or cost["currency"] != "CNY" or type(cost["amount_minor"]) is not int
            or cost["amount_minor"] != 0):
        raise ContractError("offline skeleton only supports zero CNY budget")
    return value
