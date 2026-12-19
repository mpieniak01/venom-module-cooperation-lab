"""R2b: read three canonical records in isolation, without sorting or arithmetic."""

import json
import random
from typing import Any

from . import hex_diag, l2, l2_formats
from .research import LOCAL_SECONDS

PROTOCOL = "sal-w2-read-probe-v1"
SCORER = "w2-read-v1"
CASES = ["read01"]
FORMATS = l2_formats.FORMATS.copy()
_FIELDS = ("id", "city", "next", "units")
Record = dict[str, Any]


def schedule(model: str, seed: int) -> list[dict[str, str]]:
    key = l2._keys(seed)[0]
    case = CASES[0]
    steps = [
        {
            "protocol": PROTOCOL,
            "model": model,
            "id": f"{case}-{fmt}-reference",
            "case": case,
            "cluster": case,
            "repeat": "1",
            "variant": fmt,
            "channel": "reference",
            "role": "B",
            "source": "",
            "key": key,
        }
        for fmt in FORMATS
    ]
    random.Random(seed).shuffle(steps)
    return steps


def freeze(model: str, seed: int) -> Record:
    return {
        "version": PROTOCOL,
        "mode": "development",
        "profile": "Diagnostic",
        "seed": seed,
        "population": {"models": [model], "cases": CASES.copy()},
        "hypothesis": "W2.L2",
        "difficulty": 2,
        "repeats": 1,
        "baseline": "en",
        "exploratory": FORMATS[1:],
        "metric": "strict_ordered_read",
        "unit": "case",
        "controls": ["reference"],
        "qualification": {"required_rows": 3, "fields": list(_FIELDS), "exact": True},
        "stop": {
            "manual": True,
            "timeout_seconds": LOCAL_SECONDS,
            "max_calls": len(FORMATS),
            "policy": "infrastructure_or_truncation",
        },
    }


def render(step: Record, _message: str) -> str:
    # The source is always the canonical encoder, never a previous model reply.
    return (
        "Return only a raw JSON array of three arrays, "
        "one per input record in the original order. "
        "Each inner array must contain exactly four values in this order: "
        "id (string), city (string), next (string), units (integer). "
        'Copy all values exactly, preserving accents and the string "-". '
        "Do not sort, follow links, calculate or add headings. "
        "No Markdown or explanation. "
        f"Input format: {l2_formats.hint(step['variant'])}\nMessage:\n"
        + l2.reference(step)
    )


def _valid(row: Any) -> bool:
    return (
        isinstance(row, list)
        and len(row) == 4
        and all(isinstance(s, str) for s in row[:3])
        and type(row[3]) is int
    )


def _invalid_constant(value: str) -> None:
    raise ValueError(value)


def score(step: Record, receipt: Record) -> Record:
    try:
        data = json.loads(receipt["text"], parse_constant=_invalid_constant)
        syntax = True
    except (ValueError, RecursionError):
        data = None
        syntax = False
    schema = (
        isinstance(data, list) and len(data) == 3 and all(_valid(row) for row in data)
    )
    fields = None
    if schema and not receipt.get("error"):
        rows = json.loads(step["key"])
        fields = {
            field: sum(
                row[i] == expected[field]
                for row, expected in zip(data, rows, strict=True)
            )
            for i, field in enumerate(_FIELDS)
        }
    exact = fields is not None and all(n == 3 for n in fields.values())
    issue = receipt.get("error")
    if not issue and not exact:
        issue = "incorrect" if schema else "invalid_format"
    return {
        "checks": {
            "syntax": syntax,
            "schema": schema,
            "exact": exact,
            "fields": fields,
        },
        "passed": exact,
        "issue": issue,
    }


def _recommend(row: Record | None) -> str:
    if row is None:
        return "pending"
    if row.get("error"):
        return "stop"
    if not row["original"]["checks"]["schema"]:
        return "diagnose_schema"
    return "probe_relations_and_sum" if row["original"]["passed"] else "diagnose_values"


def report(steps: list[Record], results: Record) -> Record:
    groups = []
    for step in steps:
        row = results.get(step["id"])
        grade = row["original"] if row is not None else {}
        fields = grade.get("checks", {}).get("fields")
        groups.append(
            {
                "variant": step["variant"],
                "channel": step["channel"],
                "planned": 1,
                "attempted": int(row is not None),
                "passed": int(grade.get("passed", False)),
                "scorable": int(fields is not None),
                "fields": fields,
                "issue": grade.get("issue"),
                "recommendation": _recommend(row),
                "tokens": hex_diag._tokens([row]) if row is not None else None,
            }
        )
    return {
        "read_probe": groups,
        "actual_tokens": hex_diag._tokens(list(results.values())),
        "complete": results.keys() == {s["id"] for s in steps},
        "descriptive_only": True,
        "rows": [],
        "groups": [],
        "recognition": [],
    }
