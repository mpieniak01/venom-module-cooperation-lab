"""Descriptive paired analysis of a complete W2 pilot export, without model access."""

import argparse
import json
import random
from pathlib import Path
from statistics import quantiles

from .channel import PILOT, PILOT_CASES, PILOT_FORMATS, Record
from .replay import decode, replay


def _delta(sample: list[tuple[int, int, int, int]]) -> tuple[float, float | None]:
    en, js, en_tokens, js_tokens = map(sum, zip(*sample, strict=True))
    difference = 100 * (js - en) / (len(sample) * 3)
    saving = (
        100 * (1 - (js_tokens * en) / (en_tokens * js))
        if en and js and en_tokens
        else None
    )
    return difference, saving


def _interval(values: list[float | None]) -> list[float] | None:
    valid = [v for v in values if v is not None]
    if len(valid) != len(values):
        return None
    cuts = quantiles(valid, n=40, method="inclusive")
    return [cuts[0], cuts[-1]]


def paired(rows: list[Record]) -> Record:
    if (
        len(rows) != 600
        or rows[0]["research"]["version"] != PILOT
        or not rows[0]["snapshot"]["completed"]
        or replay(rows)["differences"]
    ):
        raise ValueError("complete_verified_pilot_required")
    clusters = []
    stability = {
        fmt: {"all_passed": 0, "mixed": 0, "distinct_outputs": 0}
        for fmt in PILOT_FORMATS
    }
    for case in PILOT_CASES:
        totals = []
        passed = []
        for fmt in PILOT_FORMATS:
            group = [
                r
                for r in rows
                if r["step"]["case"] == case and r["step"]["variant"] == fmt
            ]
            if any(r["response"]["error"] for r in group):
                raise ValueError("invalid_receipt")
            totals.append(
                sum(
                    r["response"]["input_tokens"] + r["response"]["output_tokens"]
                    for r in group
                )
            )
            pairs = [r for r in group if r["step"]["channel"] == "pair"]
            count = sum(r["original"]["passed"] for r in pairs)
            passed.append(count)
            stability[fmt]["all_passed"] += int(count == 3)
            stability[fmt]["mixed"] += int(0 < count < 3)
            stability[fmt]["distinct_outputs"] += int(
                len({r["response"]["text"] for r in pairs}) > 1
            )
        clusters.append((passed[0], passed[1], totals[0], totals[1]))
    rng = random.Random(42)
    draws = [_delta(rng.choices(clusters, k=len(clusters))) for _ in range(10000)]
    diff, saving = _delta(clusters)
    return {
        "cases": len(clusters),
        "stability": stability,
        "json_minus_en_pp": diff,
        "paired_interval_pp": _interval([d for d, _ in draws]),
        "json_saving_pct": saving,
        "paired_interval_pct": _interval([s for _, s in draws]),
        "resamples": len(draws),
        "seed": 42,
        "descriptive_only": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    path = parser.parse_args().export
    print(
        json.dumps(
            paired(decode(path.read_text(encoding="utf-8"), path.suffix[1:])), indent=2
        )
    )
