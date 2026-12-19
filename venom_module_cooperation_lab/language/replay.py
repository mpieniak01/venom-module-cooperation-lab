"""Reproduce a W1 score from an exported file. No database or model access."""

import argparse
import csv
import io
import json
from pathlib import Path

from ..errors import LabError
from . import channel
from .evidence import versions
from .reports import report
from .research import outcome
from .trials import Record, replay_trial


def decode(text: str, fmt: str) -> list[Record]:
    if fmt == "json":
        return json.loads(text)
    if fmt == "jsonl":
        return [json.loads(line) for line in text.split("\n") if line.strip()]
    if fmt != "csv":
        raise ValueError("unsupported_export")
    return [
        {k: json.loads(v) for k, v in row.items()}
        for row in csv.DictReader(io.StringIO(text))
    ]


def replay(rows: list[Record]) -> Record:
    if (
        not isinstance(rows, list)
        or not rows
        or not all(isinstance(r, dict) for r in rows)
    ):
        raise ValueError("empty_export")
    first = rows[0]
    keys = ("source", "run_id", "plan_hash", "planned", "research", "snapshot")
    if any(any(r[k] != first[k] for k in keys) for r in rows):
        raise ValueError("mixed_exports")
    if (
        len({r["position"] for r in rows}) != len(rows)
        or len(rows) != first["snapshot"]["receipts"]
    ):
        raise ValueError("incomplete_export")
    ordered = sorted(rows, key=lambda r: r["position"])
    scores = [replay_trial(r) for r in ordered]
    if first["research"] and first["research"]["version"] in channel.PROTOCOLS:
        return _channel_replay(ordered, scores)
    local = first["source"] == "local"
    if local:
        receipts = {
            r["step"]["id"]: {**r["response"], "error": score["issue"]}
            for r, score in zip(ordered, scores, strict=True)
        }
        compared = report([r["step"] for r in ordered], receipts)["rows"]
    else:
        compared = [
            {**r["step"], **score} for r, score in zip(ordered, scores, strict=True)
        ]
    original = [
        r["original"] == s
        for r, s in zip(ordered, scores, strict=True)
        if r["original"] is not None
    ]
    b2 = [r for r in compared if r.get("role", "B2") == "B2"]
    protocol = first["research"]
    return dict(
        scorer=versions()["scorer"],
        receipts=len(rows),
        originals=len(original),
        differences=original.count(False) if original else None,
        b2=len(b2),
        passed_b2=sum(r["passed"] for r in b2),
        outcome=outcome(
            protocol,
            compared,
            completed=first["snapshot"]["completed"] and len(rows) == first["planned"],
            errors=sum(bool(s["issue"]) for s in scores),
            done=len(rows),
        )
        if protocol
        else None,
    )


def _channel_replay(rows: list[Record], scores: list[Record]) -> Record:
    protocol = rows[0]["research"]
    model = protocol["population"]["models"][0]
    version = protocol["version"]
    repeat = protocol.get("repeat")
    from . import live

    if version == live.PROTOCOL:
        identities = {
            m: dict(architecture=a)
            for m, a in protocol["population"]["architectures"].items()
        }
        if protocol != live.freeze(
            protocol["population"]["models"], protocol["seed"], identities
        ):
            raise ValueError("channel_plan_changed")
        steps = live.schedule(protocol)
    elif protocol != channel.freeze(model, protocol["seed"], version, repeat):
        raise ValueError("channel_plan_changed")
    else:
        steps = channel.schedule(model, protocol["seed"], version, repeat)
    receipts = {}
    instructions = {}
    differences = 0
    for i, (r, score) in enumerate(zip(rows, scores, strict=True)):
        if r["position"] != i or r["step"] != steps[i]:
            raise ValueError("channel_plan_changed")
        instructions[r["prompt_sha256"]] = r["instruction"]
        receipts[r["step"]["id"]] = {
            **r["response"],
            "original": score,
            "prompt_sha256": r["prompt_sha256"],
        }
        differences += score != r["original"]
    channel.verify(steps, receipts, instructions)
    return dict(
        scorer=channel.versions(version)["scorer"],
        receipts=len(rows),
        differences=differences,
        report=channel.report(steps, receipts),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    path = parser.parse_args().export
    try:
        result = replay(decode(path.read_text(encoding="utf-8"), path.suffix[1:]))
    except (OSError, ValueError, TypeError, KeyError, IndexError, csv.Error, LabError):
        parser.error("invalid or incomplete language export")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
