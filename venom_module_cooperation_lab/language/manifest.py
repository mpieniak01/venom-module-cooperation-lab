"""Offline SAL W1 replay manifest. No credentials, network or answer key."""

import hashlib
import json

from .notation import BENCH
from .protocol import plan, prompt


def manifest() -> list[dict[str, str]]:
    cases = [
        f"paired_{family}_{version}"
        for family in ("pools", "latency", "retention")
        for version in ("a", "b")
    ]
    lengths = [
        f"bench_{fmt}{suffix}"
        for fmt in ("map", "en", "csv")
        for suffix in ("", "_9", "_3")
    ]
    experiments = [
        ("notation", cases, list(BENCH)),
        ("length", cases[-2:], lengths),
    ]
    rows = []
    for name, keys, variants in experiments:
        for step in plan(["receiver"], keys, variants):
            text = prompt(step, "")
            rows.append(
                {
                    "experiment": name,
                    "case": step["case"],
                    "variant": step["variant"],
                    "role": step["role"],
                    "user": text,
                    "prompt_sha256": hashlib.sha256(
                        json.dumps(text).encode()
                    ).hexdigest(),
                }
            )
    return rows
