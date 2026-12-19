"""Lossless TOON for the restricted queue schema. Never infer missing data."""

import json
from typing import Any


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(items)) != len(items):
        raise ValueError("duplicate key")
    return dict(items)


def serialize_queues(raw: str, size: int) -> str:
    try:
        values = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        return ""
    if not isinstance(values, dict) or set(values) != {
        f"q{i:02}" for i in range(1, size + 1)
    }:
        return ""
    if any(type(v) is not int or v not in (15, 30, 60) for v in values.values()):
        return ""
    return _table(values)


def _table(values: dict[str, int]) -> str:
    return f"rows[{len(values)}]{{key,value}}:\n" + "\n".join(
        f"  {k},{v}" for k, v in values.items()
    )


PAIRED_FORMATS = ("paired_map", "paired_toon", "paired_json")


def paired_messages(raw: str, expected: dict[str, int]) -> tuple[dict[str, str], bool]:
    """Fan out a single sender receipt. Only the scorer uses expected values."""
    try:
        values = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        return {}, False
    if not isinstance(values, dict) or values.keys() != expected.keys():
        return {}, False
    if any(type(n) is not int or not 1 <= n <= 999999 for n in values.values()):
        return {}, False
    rows = [{"key": k, "value": v} for k, v in values.items()]
    messages = {
        "paired_map": raw,
        "paired_json": json.dumps({"rows": rows}, separators=(",", ":")),
        "paired_toon": _table(values),
    }
    return messages, list(values.items()) == list(expected.items())


def delivered(source: dict[str, Any], variant: str) -> str:
    if variant in PAIRED_FORMATS:
        return str(source.get("messages", {}).get(variant, ""))
    return str(source.get("text", ""))
