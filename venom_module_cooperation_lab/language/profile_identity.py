"""Stable, non-sensitive display key for archived generation parameters."""

import hashlib
import json
from typing import Any


def configuration(parameters: dict[str, Any]) -> str:
    digest = hashlib.sha256(json.dumps(parameters, sort_keys=True).encode()).hexdigest()
    limit = parameters.get("max_new_tokens", parameters.get("max_tokens", "?"))
    return f"T={parameters.get('temperature', '?')} · max={limit} · {digest[:16]}"


def revision(identity: dict[str, Any]) -> str | None:
    rev, digest = identity.get("revision"), identity.get("digest")
    if rev and digest and rev != digest:
        return f"{rev} · {digest}"
    return rev or digest
