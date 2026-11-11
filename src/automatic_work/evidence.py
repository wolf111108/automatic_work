"""Evidence spans and exact typed references shared by collection and verification.

This strict draft profile admits whole-source-sentence quotations. It does not
pretend substring overlap or a valid claim ID proves semantic entailment.
"""

import hashlib
import re
from urllib.parse import urlparse

from .contracts import ArtifactRef, BlobRef
from .errors import WorkflowError


def normalize(text):
    return " ".join(str(text).split())


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[。！？])|(?<=[.!?])\s+|\n+", text) if s.strip()]


def reference_for(request, artifact_type):
    refs = [
        ArtifactRef.model_validate(r.model_dump(mode="json") if hasattr(r, "model_dump") else r)
        for r in getattr(request, "input_refs", [])
    ]
    found = [r for r in refs if r.artifact_type == artifact_type]
    if len(found) != 1:
        raise WorkflowError("E_REF_MISMATCH", f"Exactly one {artifact_type} reference is required")
    return found[0].model_dump(mode="json")


def policy_for(config, url):
    """Source classification is an operator decision, not a model-produced field."""
    parsed = urlparse(url)
    policy = (getattr(config, "source_policies", {}) or {}).get((parsed.hostname or "").lower(), {})
    if not parsed.path.startswith(policy.get("path_prefix", "/")):
        return {}
    return policy


def evidence_text(source, store):
    raw_ref = source.get("extracted_text_ref")
    if not raw_ref:
        # Do not accept unbacked excerpts, even when labeled primary.
        raise WorkflowError("E_EVIDENCE_MISSING", "Source has no hashed extracted-text snapshot")
    ref = BlobRef.model_validate(raw_ref)
    data = store.read(ref.uri, ref.sha256)
    if hashlib.sha256(data).hexdigest() != source.get("content_digest"):
        raise WorkflowError("E_EVIDENCE_DIGEST", "Source text digest differs from snapshot")
    return data.decode("utf-8")


def located_quote(statement, evidence, source, store):
    """A complete sentence, exactly located; a clipped negation cannot pass."""
    text = evidence_text(source, store)
    quote = evidence.get("quote")
    if not isinstance(quote, str) or normalize(quote) != normalize(statement):
        return None
    if normalize(quote) not in {normalize(s) for s in sentences(text)}:
        return None
    start = text.find(quote)
    if start < 0:  # whitespace rewriting must not silently invent offsets
        return None
    return {
        "source_id": source["source_id"],
        "quote": quote,
        "start": start,
        "end": start + len(quote),
        "text_ref": source["extracted_text_ref"],
        "locator": f"{source['canonical_url']}#text-offset={start}:{start + len(quote)}",
    }
