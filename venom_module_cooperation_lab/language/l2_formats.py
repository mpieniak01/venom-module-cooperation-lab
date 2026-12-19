"""Restricted, lossless encodings of three linked records for W2 L2."""

import json
import re
from typing import Any

FORMATS = ["en", "json", "toon", "csv", "kv"]
_FIELDS = ["id", "city", "next", "units"]
_CSV = ",".join(_FIELDS)
_TOON = "rows[3]{" + _CSV + "}:"
_TEMPLATES = {
    "en": "Node {id} in {city} has {units} units and links to {next}.",
    "kv": "id={id};city={city};next={next};units={units}",
    "csv": "{id},{city},{next},{units}",
    "toon": "  {id},{city},{next},{units}",
}
_HINTS = {
    "en": "English, one line per record exactly: "
    "Node ID in CITY has UNITS units and links to NEXT.",
    "kv": "Key-value, one line per record exactly: "
    "id=ID;city=CITY;next=NEXT;units=UNITS",
    "csv": f"CSV, header {_CSV} then three comma-separated lines, no quotes or spaces.",
    "toon": f"TOON, header {_TOON} then three comma-separated lines, "
    'each indented two spaces. Only the end marker "-" is quoted.',
    "json": "Compact JSON array of three objects with keys "
    "id,city,next,units in order. Only units is numeric.",
}
Row = dict[str, Any]


def hint(fmt: str) -> str:
    if fmt not in _HINTS:
        raise ValueError("unknown_format")
    return _HINTS[fmt]


def _check(rows: list[Row]) -> None:
    if not isinstance(rows, list) or len(rows) != 3:
        raise ValueError("invalid_count")
    for row in rows:
        if (
            not isinstance(row, dict)
            or list(row) != _FIELDS
            or not all(isinstance(row[k], str) for k in _FIELDS[:3])
            or not re.fullmatch("[A-Z]", row["id"])
            or not re.fullmatch("[A-Z-]", row["next"])
            or not all(part.isalpha() for part in row["city"].split("-"))
            or type(row["units"]) is not int
            or not 1 <= row["units"] <= 9
        ):
            raise ValueError("invalid_record")


def encode(fmt: str, rows: list[Row]) -> str:
    hint(fmt)
    _check(rows)
    if fmt == "json":
        return json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    if fmt == "toon":
        rows = [dict(row, next='"-"') if row["next"] == "-" else row for row in rows]
    header = {"csv": [_CSV], "toon": [_TOON]}.get(fmt, [])
    return "\n".join(header + [_TEMPLATES[fmt].format(**row) for row in rows])


def _unique(items: list[tuple[str, Any]]) -> Row:
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("duplicate_field")
    return obj


def _line(fmt: str, line: str) -> Row:
    if fmt == "toon":
        line = line.replace(',"-",', ",-,")
    template = re.escape(_TEMPLATES[fmt])
    for key in _FIELDS:
        pattern = {
            "city": r"[^\W\d_-]+(?:-[^\W\d_-]+)*",
            "units": "[1-9]",
            "id": "[A-Z]",
            "next": "[A-Z-]",
        }[key]
        template = template.replace(re.escape("{" + key + "}"), f"(?P<{key}>{pattern})")
    match = re.fullmatch(template, line)
    if not match:
        raise ValueError("invalid_line")
    return {k: int(match[k]) if k == "units" else match[k] for k in _FIELDS}


def parse(fmt: str, text: str) -> list[Row]:
    hint(fmt)
    if fmt == "json":
        try:
            rows: list[Row] = json.loads(text, object_pairs_hook=_unique)
        except RecursionError as exc:
            raise ValueError("invalid_json") from exc
    else:
        lines = text.replace("\r\n", "\n").removesuffix("\n").split("\n")
        if fmt in ("csv", "toon") and lines.pop(0) != (_CSV if fmt == "csv" else _TOON):
            raise ValueError("invalid_header")
        rows = [_line(fmt, line) for line in lines]
    _check(rows)
    return rows
