"""Compare three verified W2 L2 exports, resampling whole paired cases."""

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from . import l2
from .channel import Record
from .pilot_analysis import _delta, _interval
from .replay import decode, replay


def _validate(blocks: list[list[Record]]) -> None:
    if len(blocks) != 3 or any(len(block) != 500 for block in blocks):
        raise ValueError("three_complete_blocks_required")
    first = blocks[0][0]
    common = ("model_name", "parameters", "versions", "provider", "source")
    if len({block[0]["run_id"] for block in blocks}) != 3 or {
        block[0]["research"].get("repeat") for block in blocks
    } != {1, 2, 3}:
        raise ValueError("distinct_repeats_required")
    for block in blocks:
        head = block[0]
        protocol = head["research"]
        if (
            protocol["version"] != l2.PROTOCOL
            or protocol["seed"] != first["research"]["seed"]
            or protocol["population"] != first["research"]["population"]
            or head["planned"] != 500
            or not head["snapshot"]["completed"]
            or replay(block)["differences"]
        ):
            raise ValueError("unverified_block")
        for r in block:
            data = r["response"]
            if (
                any(r[k] != first[k] for k in common)
                or data["error"]
                or any(
                    type(data[k]) is not int or data[k] < 0
                    for k in ("input_tokens", "output_tokens")
                )
            ):
                raise ValueError("incompatible_receipt")


def _tokens(rows: list[Record]) -> int:
    return sum(
        r["response"]["input_tokens"] + r["response"]["output_tokens"] for r in rows
    )


def _summary(rows: list[Record]) -> Record:
    groups = {
        ch: [r for r in rows if r["step"]["channel"] == ch]
        for ch in ("sender", *l2.CHANNELS)
    }
    totals = {
        ch: sum(r["original"]["passed"] for r in group) for ch, group in groups.items()
    }
    messages = groups["sender"]
    senders = {r["step"]["id"]: r["original"]["passed"] for r in messages}
    pairs = groups["pair"]
    stable = [
        sum(r["original"]["passed"] for r in pairs if r["step"]["case"] == case)
        for case in l2.CASES
    ]
    tokens = _tokens(rows)
    exchange = _tokens(messages + pairs)
    passed = totals["pair"]
    return dict(
        **totals,
        both=sum(
            senders[r["step"]["source"]] and r["original"]["passed"] for r in pairs
        ),
        delivered=sum(r["original"]["source_passed"] for r in groups["swapped"]),
        fields={
            k: sum(r["original"]["checks"][k] for r in pairs)
            for k in ("schema", "route", "total")
        },
        all_three=stable.count(3),
        mixed=sum(0 < n < 3 for n in stable),
        message_tokens=sum(r["response"]["output_tokens"] for r in messages),
        exchange_tokens=exchange,
        total_tokens=tokens,
        tokens_per_success=tokens / passed if passed else None,
        exchange_per_success=exchange / passed if passed else None,
        seconds=sum(r["response"]["seconds"] for r in rows),
    )


def compare(blocks: list[list[Record]]) -> Record:
    _validate(blocks)
    rows = [r for block in blocks for r in block]
    by_format = {
        fmt: [r for r in rows if r["step"]["variant"] == fmt] for fmt in l2.FORMATS
    }
    result = {fmt: _summary(group) for fmt, group in by_format.items()}
    for fmt in l2.FORMATS[1:]:
        clusters = []
        for case in l2.CASES:
            groups = [
                [r for r in by_format[f] if r["step"]["case"] == case]
                for f in ("en", fmt)
            ]
            a, b = [
                sum(
                    r["original"]["passed"]
                    for r in group
                    if r["step"]["channel"] == "pair"
                )
                for group in groups
            ]
            clusters.append((a, b, _tokens(groups[0]), _tokens(groups[1])))
        rng = random.Random(42)
        draws = [_delta(rng.choices(clusters, k=len(clusters))) for _ in range(10000)]
        diff, saving = _delta(clusters)
        result[fmt].update(
            minus_en_pp=diff,
            interval_pp=_interval([d for d, _ in draws]),
            saving_pct=saving,
            interval_pct=_interval([s for _, s in draws]),
        )
    return {
        "cases": len(l2.CASES),
        "formats": result,
        "resamples": 10000,
        "seed": 42,
        "descriptive_only": True,
    }


def _sender_pattern(row: Record) -> str:
    """Post-hoc surface diagnostics. Never change the message seen by B."""
    if row["original"]["passed"]:
        return "strict"
    step = row["step"]
    text = row["response"]["text"].strip()
    if step["variant"] == "en":
        ref = l2.reference(step)
        if text == ref.replace("Node ", ""):
            return "missing_node"
        if text == ref.replace("Node ", "Node ID "):
            return "extra_id"
    if step["variant"] == "toon" and text.startswith("TOON, header "):
        body = text.removeprefix("TOON, header ")
        suffix = '\n"-"'
        try:
            if l2.parse("toon", body.removesuffix(suffix)) == json.loads(step["key"]):
                return "header_and_suffix" if body.endswith(suffix) else "header"
        except ValueError:
            pass
    return "unresolved"


def _pair_pattern(row: Record) -> str:
    checks = row["original"]["checks"]
    if not checks["schema"]:
        return "invalid_schema"
    if checks["route"]:
        return "success" if checks["total"] else "total_only_wrong"
    return "route_only_wrong" if checks["total"] else "both_wrong"


def audit(blocks: list[list[Record]]) -> Record:
    """Describe duplication and failure modes without refitting the frozen scorer."""
    _validate(blocks)
    rows = [r for block in blocks for r in block]
    channels = {}
    answers: dict[str, set[str]] = defaultdict(set)
    outcomes: dict[str, set[bool]] = defaultdict(set)
    for r in rows:
        prompt = r["instruction"]
        answers[prompt].add(r["response"]["text"])
        if r["step"]["channel"] in ("pair", "reference", "swapped"):
            key = "source_passed" if r["step"]["channel"] == "swapped" else "passed"
            outcomes[prompt].add(r["original"][key])
    for name in ("sender", *l2.CHANNELS):
        group = [r for r in rows if r["step"]["channel"] == name]
        channels[name] = {
            "calls": len(group),
            "tokens": _tokens(group),
            "distinct": len({r["instruction"] for r in group}),
        }
    formats = {}
    for fmt in l2.FORMATS:
        group = [r for r in rows if r["step"]["variant"] == fmt]
        senders = [r for r in group if r["step"]["channel"] == "sender"]
        pairs = [r for r in group if r["step"]["channel"] == "pair"]
        refs = {
            (r["step"]["case"], r["step"]["repeat"]): r
            for r in group
            if r["step"]["channel"] == "reference"
        }
        formats[fmt] = {
            "sender": Counter(map(_sender_pattern, senders)),
            "receiver": Counter(map(_pair_pattern, pairs)),
            "reference_overlap": sum(
                r["instruction"]
                == refs[r["step"]["case"], r["step"]["repeat"]]["instruction"]
                for r in pairs
            ),
            "stable_cases": sum(
                len(
                    {
                        r["original"]["passed"]
                        for r in pairs
                        if r["step"]["case"] == case
                    }
                )
                == 1
                for case in l2.CASES
            ),
        }
    return {
        "calls": len(rows),
        "tokens": _tokens(rows),
        "distinct": len(answers),
        "varying_text": sum(len(v) > 1 for v in answers.values()),
        "delivered_prompts": len(outcomes),
        "varying_success": sum(len(v) > 1 for v in outcomes.values()),
        "channels": channels,
        "formats": formats,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exports", type=Path, nargs=3)
    parser.add_argument(
        "--audit", action="store_true", help="Summarize repetition and failure modes"
    )
    args = parser.parse_args()
    files = args.exports
    analyze = audit if args.audit else compare
    print(
        json.dumps(
            analyze(
                [
                    decode(path.read_text(encoding="utf-8"), path.suffix[1:])
                    for path in files
                ]
            ),
            indent=2,
        )
    )
