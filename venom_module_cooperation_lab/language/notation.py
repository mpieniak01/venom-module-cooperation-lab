"""Fixed receiver inputs for W1. Only trusted integer maps with simple field names."""

import json
import re

from .cases import CASES, PAIRED
from .hybrid import _table

FULL = ("map", "json", "toon", "tron", "csv", "en")
SHORT = ("map", "csv", "en")
BENCH = tuple("bench_" + fmt for fmt in FULL)
FILTERED = tuple(f"bench_{fmt}_{n}" for fmt in SHORT for n in (3, 9))


def subset(key: str, size: int) -> dict[str, int]:
    """Read keys from the trusted code template, never from answers or scores."""
    values = PAIRED[key]
    required = set(re.findall(r'(?a)"([a-z][a-z\d_]*)": _\d+_', CASES[key].code))
    if len(required) != 3 or not required.issubset(values):
        raise ValueError("invalid_projection")
    extras = [k for k in values if k not in required]
    keep = required.union(extras[: size - len(required)])
    return {k: v for k, v in values.items() if k in keep}


def notation(key: str, variant: str) -> str:
    if key not in PAIRED or variant not in BENCH + FILTERED:
        raise ValueError("invalid_notation")
    fmt, _, size = variant.removeprefix("bench_").partition("_")
    values = subset(key, int(size)) if size else PAIRED[key]
    return serialize(values, fmt)


def serialize(values: dict[str, int], fmt: str) -> str:
    if fmt == "map":
        return json.dumps(values, separators=(",", ":"))
    if fmt == "toon":
        return _table(values)
    if fmt == "csv":
        return "key,value\n" + "\n".join(f"{k},{v}" for k, v in values.items())
    if fmt == "en":
        return "Set " + ", ".join(f"{k} to {v}" for k, v in values.items()) + "."
    if fmt == "tron":
        rows = ",".join(f'A("{k}",{v})' for k, v in values.items())
        return 'class A: key,value\n\n{"rows":[' + rows + "]}"
    return json.dumps(
        {"rows": [{"key": k, "value": v} for k, v in values.items()]},
        separators=(",", ":"),
    )
