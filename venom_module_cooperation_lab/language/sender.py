"""W1 fixed sender probes. Only the small requested table profiles are accepted."""

import json
import re
from typing import Any

MAPS = {
    "queue": {"zone": "eu,west", "retry": 4, "enabled": True},
    "cache": {"enabled": False, "ttl": 30, "tag": "blue,green"},
}
PROBES = {
    f"{key}_{fmt}": (key, fmt) for key in MAPS for fmt in ("json", "tron", "toon")
}


def request(probe: str) -> dict[str, str]:
    key, fmt = PROBES[probe]
    values = ", ".join(f"{k} is {json.dumps(v)}" for k, v in MAPS[key].items())
    user = (
        f"Encode this configuration in {fmt.upper()} only. "
        "Return an object with a single field rows containing an array of records "
        "with fields key and value in that order. "
        "Preserve record order and scalar types. "
        "No markdown or commentary. "
        + {
            "tron": "Use TRON (Token Reduced Object Notation), class A for records. ",
            "toon": "Use TOON (Token-Oriented Object Notation) tabular form "
            "with comma delimiter. ",
            "json": "",
        }[fmt]
        + f"Configuration: {values}."
    )
    return {
        "case": key,
        "variant": "bench_" + fmt,
        "experiment": "sender_v1",
        "role": "A",
        "user": user,
    }


def unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(items)) != len(items):
        raise ValueError("duplicate")
    return dict(items)


def _decode_json(text: str) -> list[dict[str, Any]]:
    obj = json.loads(text, object_pairs_hook=unique)
    if (
        not isinstance(obj, dict)
        or list(obj) != ["rows"]
        or not isinstance(obj["rows"], list)
    ):
        raise ValueError("schema")
    rows = obj["rows"]
    if not all(isinstance(r, dict) and list(r) == ["key", "value"] for r in rows):
        raise ValueError("columns")
    return rows


def _decode_toon(text: str) -> list[dict[str, Any]]:
    header, *lines = text.splitlines()
    if header != f"rows[{len(lines)}]{{key,value}}:":
        raise ValueError("header")
    result = []
    for line in lines:
        row = re.fullmatch(r' {2}([a-z_]+|"[a-z_]+"),(.+)', line)
        if not row:
            raise ValueError("record")
        result.append({"key": row[1].strip('"'), "value": json.loads(row[2])})
    return result


def decode(fmt: str, text: str) -> list[dict[str, Any]]:
    if fmt == "json":
        return _decode_json(text)
    if fmt == "toon":
        return _decode_toon(text)
    match = re.fullmatch(
        r'class A: *key, *value\s+\{\s*"rows"\s*:\s*\[(.*)\]\s*\}', text, re.S
    )
    if not match:
        raise ValueError("class")
    parts = re.split(
        r"\)\s*,\s*A\(", match[1].strip().removeprefix("A(").removesuffix(")")
    )
    if not match[1].strip().startswith("A(") or not match[1].strip().endswith(")"):
        raise ValueError("record")
    result = []
    for part in parts:
        key, value = json.loads("[" + part + "]")
        result.append({"key": key, "value": value})
    return result


def grade(case: str, variant: str, text: str) -> dict[str, bool]:
    expected = MAPS[case]
    try:
        rows = decode(variant.removeprefix("bench_"), text.strip())
        if not all(
            isinstance(r["key"], str) and type(r["value"]) in (str, int, bool)
            for r in rows
        ):
            raise ValueError("type")
    except (ValueError, RecursionError):
        return {"format": False}
    return {
        "format": True,
        "keys": [r["key"] for r in rows] == list(expected),
        "values": [json.dumps(r["value"]) for r in rows]
        == [json.dumps(v) for v in expected.values()],
    }


def diagnostic(case: str, variant: str, text: str) -> str | None:
    """Identify lossless JSON fallbacks without changing the strict sender score."""
    fenced = re.fullmatch(r"`{3}json[ \t\r]*\n(.*)\n`{3}", text.strip(), re.S)
    if (
        variant == "bench_json"
        and fenced
        and all(grade(case, variant, fenced[1]).values())
    ):
        return "markdown_json"
    if variant == "bench_tron" and all(grade(case, "bench_json", text).values()):
        return "plain_json"
    return None
