"""R7 v1. A fixed projection, never a dump of a lab database."""

import hashlib
import json
from pathlib import Path
from typing import Any, NotRequired

from pydantic import TypeAdapter
from typing_extensions import TypedDict

from . import archive_report, datasets, turing

Row = dict[str, Any]
NAME = "research-profiles"


class Comparison(TypedDict):
    peer: str
    value: int
    total: int
    other: int


class Measurement(TypedDict):
    source: str
    run: str
    created: float
    dimension: str
    metric: str
    protocol: str
    units: int
    tokens: int | None
    cost_usd: float | None
    total: int
    planned: int
    value: int | None
    condition: NotRequired[str | None]
    status: NotRequired[str]
    sensitivity: NotRequired[list[float]]
    common: NotRequired[list[Comparison]]


class Card(TypedDict):
    model: str
    revision: str | None
    configuration: str
    backend: str
    evidence: list[Measurement]


class Archive(TypedDict):
    skipped: int
    profiles: list[Card]


ARCHIVE: TypeAdapter[Archive] = TypeAdapter(Archive)


def encode(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def lines(records: list[Row]) -> bytes:
    return b"".join(encode(row) + b"\n" for row in records)


def freeze(data: Row) -> Row:
    # TypedDict projection drops extra keys at every level, including raw text.
    clean = ARCHIVE.validate_python(data, strict=True)
    records: list[Row] = [
        {"key": "coverage", "payload": dict(skipped=clean["skipped"])}
    ]
    for card in clean["profiles"]:
        for evidence in card["evidence"]:
            if "common" in evidence:
                evidence["common"].sort(key=encode)
        card["evidence"].sort(key=encode)
        identity = [
            card["model"],
            card["revision"],
            card["backend"],
            card["configuration"],
        ]
        records.append(
            {"key": hashlib.sha256(encode(identity)).hexdigest(), "payload": dict(card)}
        )
    records.sort(key=lambda r: str(r["key"]))
    digest = hashlib.sha256(lines(records)).hexdigest()
    manifest = {
        "name": NAME,
        "version": "v1-" + digest,
        "sha256": digest,
        "source": "Venom Cooperation Lab / language/profiles",
        "revision": "R6-projection-v1",
        "license": "NOASSERTION",
        "language": "mul",
        "split": "archived-observations",
        "keys": ["key"],
        "adapted": True,
        "transformations": ["R6 aggregates only", "allowlist-v1", "canonical-jsonl-v1"],
        "schema": {"key": "string", "payload": "object"},
    }
    return {"manifest": manifest, "records": records}


def restore(bundle: Row) -> Row:
    records = bundle["records"]
    archive = {
        "skipped": next(
            (r["payload"]["skipped"] for r in records if r["key"] == "coverage"), None
        ),
        "profiles": [r["payload"] for r in records if r["key"] != "coverage"],
    }
    if encode(freeze(archive)) != encode(bundle):
        raise ValueError("invalid_snapshot")
    return archive


def markdown(bundle: Row) -> bytes:
    return archive_report.render(restore(bundle), bundle["manifest"]["sha256"]).encode()


def save(root: Path, bundle: Row) -> str:
    restore(bundle)
    manifest = datasets.import_dataset(
        root, bundle["manifest"], lines(bundle["records"])
    )
    return str(manifest["version"])


def load(root: Path, version: str) -> Row:
    manifest, records = datasets.read_dataset(root, NAME, version)
    return {"manifest": manifest, "records": records}


def register_r4(root: Path) -> Row:
    # Preserve the original input separately. Index only the pinned excerpt hashes.
    if not turing.available(root):
        raise ValueError("unavailable_r4_source")
    content = (root / turing.FILE).read_bytes()
    if hashlib.sha256(content).hexdigest() != turing.SHA:
        raise ValueError("unexpected_r4_source")
    records = [
        {"pair": i, "label": label, "sha256": hashlib.sha256(encode(texts)).hexdigest()}
        for i, pair in enumerate(json.loads(content), 1)
        for label, texts in zip(("H", "M"), pair, strict=True)
    ]
    data = lines(records)
    return datasets.import_dataset(
        root / "datasets",
        {
            "name": "convai-r4-index",
            "version": "v1",
            "sha256": hashlib.sha256(data).hexdigest(),
            "source": "deepmipt/turing-data · data_train_1501534800.json",
            "revision": turing.FILE + "@sha256:" + turing.SHA,
            "license": "Apache-2.0",
            "language": "en",
            "split": "train",
            "keys": ["pair", "label"],
            "adapted": True,
            "transformations": [
                "ConvAI 2017, zero-based pairs (158,21),(429,72),(939,51),(647,155)",
                "six alternating turns, whitespace normalized, second speaker H or M",
                "SHA-256 of canonical JSON text array, no transcript retained in index",
            ],
            "schema": {"pair": "integer", "label": "string", "sha256": "string"},
        },
        data,
    )
