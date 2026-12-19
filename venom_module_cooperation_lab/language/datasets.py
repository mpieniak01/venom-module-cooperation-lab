"""R7 local, immutable research datasets. No code or links are evaluated."""

import hashlib
import json
import math
import os
import re
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

MAX_DATA = 64 * 1024**2
MAX_MANIFEST = 64 * 1024
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
_TEXT = {"source", "revision", "license", "language", "split"}
_FIELDS = _TEXT | {
    "name",
    "version",
    "sha256",
    "schema",
    "keys",
    "transformations",
    "adapted",
}
_TYPES = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "object": (dict,),
    "array": (list,),
}

Row = dict[str, Any]


def _unique(items: list[tuple[str, Any]]) -> Row:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate_json_key")
    return result


def _finite(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite_number")
    return number


def parse_object(data: bytes) -> Row:
    try:
        value = json.loads(
            data.decode("utf8"),
            object_pairs_hook=_unique,
            parse_float=_finite,
            parse_constant=_finite,
        )
        if isinstance(value, dict):
            return value
    except (ValueError, RecursionError) as exc:
        raise ValueError("invalid_json") from exc
    raise ValueError("expected_object")


def _filename(name: str, version: str) -> str:
    if not all(isinstance(s, str) and _NAME.fullmatch(s) for s in (name, version)):
        raise ValueError("invalid_dataset_identity")
    return f"{name}@{version}.r7"


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _strings(items: Any) -> bool:
    return isinstance(items, list) and all(_text(s) for s in items)


def parse_manifest(data: bytes) -> Row:
    if len(data) > MAX_MANIFEST:
        raise ValueError("manifest_too_large")
    m = parse_object(data)
    if set(m) != _FIELDS or not all(_text(m[k]) for k in _TEXT):
        raise ValueError("invalid_manifest_fields")
    _filename(m["name"], m["version"])
    if not isinstance(m["sha256"], str) or not re.fullmatch(
        "[a-f0-9]{64}", m["sha256"]
    ):
        raise ValueError("invalid_sha256")
    steps = m["transformations"]
    if (
        not isinstance(m["adapted"], bool)
        or not _strings(steps)
        or (m["adapted"] and not steps)
    ):
        raise ValueError("invalid_transformations")
    schema = m["schema"]
    if not isinstance(schema, dict) or not all(
        _text(k) and isinstance(t, str) and t.removesuffix("?") in _TYPES
        for k, t in schema.items()
    ):
        raise ValueError("invalid_schema")
    keys = m["keys"]
    if (
        not _strings(keys)
        or not keys
        or len(set(keys)) != len(keys)
        or any(schema.get(k) not in ("integer", "string") for k in keys)
    ):
        raise ValueError("invalid_primary_key")
    return m


def _matches(value: Any, kind: str) -> bool:
    if value is None:
        return kind.endswith("?")
    return type(value) in _TYPES[kind.removesuffix("?")]


def _records(m: Row, data: bytes) -> list[Row]:
    if not data or len(data) > MAX_DATA:
        raise ValueError("invalid_dataset_size")
    if hashlib.sha256(data).hexdigest() != m["sha256"]:
        raise ValueError("dataset_checksum_mismatch")
    rows = []
    seen = set()
    schema = m["schema"]
    for i, line in enumerate(data.removesuffix(b"\n").split(b"\n"), 1):
        try:
            row = parse_object(line)
        except ValueError as exc:
            raise ValueError(f"invalid_record:{i}") from exc
        if row.keys() != schema.keys() or not all(
            _matches(row[k], t) for k, t in schema.items()
        ):
            raise ValueError(f"schema_mismatch:{i}")
        key = tuple(row[k] for k in m["keys"])
        if any(isinstance(v, str) and not v.strip() for v in key) or key in seen:
            raise ValueError(f"invalid_record_key:{i}")
        seen.add(key)
        rows.append(row)
    return rows


def read_dataset(root: Path, name: str, version: str) -> tuple[Row, list[Row]]:
    """Check identity, header, raw bytes and row contract before returning records."""
    path = root / _filename(name, version)
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("invalid_dataset_file")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        checksum = stream.readline(65)
        header = stream.readline(MAX_MANIFEST + 1)
        if checksum != hashlib.sha256(header).hexdigest().encode() + b"\n":
            raise ValueError("manifest_checksum_mismatch")
        m = parse_manifest(header)
        if (m["name"], m["version"]) != (name, version):
            raise ValueError("dataset_identity_mismatch")
        return m, _records(m, stream.read(MAX_DATA + 1))


def import_dataset(root: Path, manifest: Row, data: bytes) -> Row:
    """Validate first, publish atomically without replacing an earlier version."""
    header = (
        json.dumps(
            manifest,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
        + b"\n"
    )
    m = parse_manifest(header)
    _records(m, data)
    name, version = m["name"], m["version"]
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=root) as temp:
        temp.write(hashlib.sha256(header).hexdigest().encode() + b"\n")
        temp.write(header)
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
        try:
            os.link(temp.name, root / _filename(name, version))
        except FileExistsError:
            old, _ = read_dataset(root, name, version)
            if old != m:
                raise ValueError("dataset_version_conflict") from None
    return m
