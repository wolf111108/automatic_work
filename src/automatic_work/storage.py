"""Local content-addressed immutable storage with integrity checks."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

class IntegrityError(ValueError):
    pass

class ArtifactStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        (self.root / "objects").mkdir(parents=True, exist_ok=True)

    def put_json(self, data: dict[str, Any]) -> tuple[str, str]:
        raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        dest = self.root / "objects" / digest
        # Create an immutable target without overwriting an existing object.
        fd, tmp = tempfile.mkstemp(prefix=".staging-", dir=dest.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(tmp, dest)
            except FileExistsError:
                pass
        finally:
            os.unlink(tmp)
        self.read_json(digest)
        return f"object:sha256:{digest}", digest

    def read_json(self, digest: str) -> dict[str, Any]:
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise IntegrityError("invalid object digest")
        raw = (self.root / "objects" / digest).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise IntegrityError("artifact hash mismatch")
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise IntegrityError("artifact must be an object")
        return value
