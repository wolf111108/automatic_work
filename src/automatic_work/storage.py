"""Immutable, content-addressed local storage. Never dereference arbitrary URLs."""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from uuid import uuid4

from .contracts import ArtifactEnvelope, ArtifactRef, BlobRef, VersionRef, utcnow
from .errors import WorkflowError


def canonical_bytes(value: dict) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


class ObjectStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, data: bytes) -> tuple[str, str]:
        digest = hashlib.sha256(data).hexdigest()
        path = self.root / digest
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".staging-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(tmp, path)  # Atomic, no replacement of immutable objects.
            except FileExistsError:
                pass
            self.read(f"object://sha256/{digest}", digest)
        finally:
            os.unlink(tmp)
        return f"object://sha256/{digest}", digest

    def read(self, uri: str, digest: str) -> bytes:
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or uri != f"object://sha256/{digest}":
            raise WorkflowError(
                "E_OBJECT_URI", "Only local content-addressed references are supported"
            )
        path = self.root / digest
        if path.is_symlink():
            raise WorkflowError("E_OBJECT_URI", "Symlinked objects are not supported")
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise WorkflowError("E_OBJECT_MISSING", "Referenced object is unavailable") from exc
        if hashlib.sha256(data).hexdigest() != digest:
            raise WorkflowError("E_HASH_MISMATCH", "Object integrity check failed")
        return data

    def blob(self, data: bytes, media_type: str = "application/json") -> BlobRef:
        uri, digest = self.put(data)
        return BlobRef(
            blob_id=str(uuid4()),
            uri=uri,
            sha256=digest,
            bytes=len(data),
            media_type=media_type,
            created_at=utcnow(),
            access_class="internal",
            retention_class="fixture",
            rights_ref=None,
        )

    def snapshot(self, name: str, value: dict) -> VersionRef:
        uri, digest = self.put(canonical_bytes(value))
        return VersionRef(id=name, version="1.0.0", digest=digest, uri=uri)

    def artifact(self, envelope: ArtifactEnvelope) -> ArtifactRef:
        # Re-validate so callers cannot bypass contract checks with model_construct.
        envelope = ArtifactEnvelope.model_validate_json(envelope.model_dump_json())
        self.verify_nested(envelope.model_dump(mode="json"))
        uri, digest = self.put(canonical_bytes(envelope.model_dump(mode="json")))
        return ArtifactRef(
            artifact_id=envelope.artifact_id,
            artifact_type=envelope.artifact_type,
            revision=envelope.revision,
            schema_version=envelope.schema_version,
            uri=uri,
            sha256=digest,
        )

    def load(self, ref: ArtifactRef) -> ArtifactEnvelope:
        envelope = ArtifactEnvelope.model_validate_json(self.read(ref.uri, ref.sha256))
        if any(
            getattr(ref, k) != getattr(envelope, k)
            for k in ("artifact_id", "artifact_type", "revision", "schema_version")
        ):
            raise WorkflowError("E_REF_MISMATCH", "Artifact reference does not match its envelope")
        self.verify_nested(envelope.model_dump(mode="json"))
        return envelope

    def verify_nested(self, value):
        if isinstance(value, dict):
            if "uri" in value and ("sha256" in value or "digest" in value):
                data = self.read(value["uri"], value.get("sha256", value.get("digest")))
                if "bytes" in value and len(data) != value["bytes"]:
                    raise WorkflowError("E_SIZE_MISMATCH", "Blob byte length does not match")
            for item in value.values():
                self.verify_nested(item)
        elif isinstance(value, list):
            for item in value:
                self.verify_nested(item)
