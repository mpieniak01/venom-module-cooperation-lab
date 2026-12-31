"""Offline replay of fixed view budgets against common DEV person signals."""

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..language.research_cli import limited, write_new_report


class View(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    contains_person: bool
    elapsed_ms: float = Field(gt=0, allow_inf_nan=False, le=1e9)


class Pair(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    partition: Literal["diagnostic_dev_only"]
    condition: Literal["daylight_offline", "dusk_offline"]
    window: str = Field(pattern=r"^window_[0-9]{2}$")
    slot: int = Field(ge=0)
    rider: View
    xiaomi: View
    human_label: bool | None = None


def replay(windows: list[list[Pair]], cycle: int, policy: str) -> dict:
    calls = age = 0
    elapsed = 0.0
    references = ["proxy_or", "proxy_and"]
    if windows[0][0].human_label is not None:
        references.append("human_label")
    counts = {ref: dict(tp=0, tn=0, fp=0, fn=0) for ref in references}
    for rows in windows:
        previous = 0
        prediction = False
        for i, row in enumerate(rows):
            if policy == "pair" and i % cycle == 0:
                observed = [row.rider, row.xiaomi]
            elif policy != "pair" and i % (cycle // 2) == 0:
                observed = [row.rider if policy == "rider" else row.xiaomi]
            else:
                observed = []
            if observed:
                previous = i
                calls += len(observed)
                elapsed += sum(v.elapsed_ms for v in observed)
                prediction = any(v.contains_person for v in observed)
            age += i - previous
            a, b = row.rider.contains_person, row.xiaomi.contains_person
            labels = {
                "proxy_or": a or b,
                "proxy_and": a and b,
                "human_label": row.human_label,
            }
            for ref in references:
                code = ("t" if labels[ref] == prediction else "f") + (
                    "p" if prediction else "n"
                )
                counts[ref][code] += 1
    return dict(
        policy=policy,
        calls=calls,
        historical_ms_sum=round(elapsed, 2),
        mean_age_slots=age / sum(map(len, windows)),
        counts=counts,
    )


def compare(data: bytes, slots: int, cycle: int) -> dict:
    if slots <= 0 or cycle < 2 or cycle % 2 or slots % cycle:
        raise ValueError("use complete even cycles")
    groups: dict[tuple[str, str], list[Pair]] = defaultdict(list)
    has_labels = set()
    for line in data.splitlines():
        row = Pair.model_validate_json(line)
        groups[row.condition, row.window].append(row)
        has_labels.add(row.human_label is not None)
    if len(has_labels) != 1:
        raise ValueError("empty input or partial human labels")
    conditions: dict[str, list[list[Pair]]] = defaultdict(list)
    excluded = 0
    for (condition, _), rows in sorted(groups.items()):
        rows.sort(key=lambda r: r.slot)
        if len(rows) < slots or any(i != r.slot for i, r in enumerate(rows)):
            raise ValueError("incomplete or duplicate slots")
        conditions[condition].append(rows[:slots])
        excluded += len(rows) - slots
    return dict(
        partition="diagnostic_dev_only",
        input_sha256=hashlib.sha256(data).hexdigest(),
        slots_per_window=slots,
        cycle_slots=cycle,
        calls_per_window=2 * (slots // cycle),
        excluded_tail_pairs=excluded,
        human_labels=has_labels.pop(),
        conditions={
            k: dict(
                windows=len(ws),
                pairs=slots * len(ws),
                results=[replay(ws, cycle, p) for p in ("rider", "xiaomi", "pair")],
            )
            for k, ws in conditions.items()
        },
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    for name in ("input", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("slots", "cycle"):
        parser.add_argument("--" + name, type=int, required=True)
    args = parser.parse_args(argv)
    try:
        result = compare(
            limited(args.input, 16 * 1024**2, args.root), args.slots, args.cycle
        )
        write_new_report(args.output, json.dumps(result, indent=2) + "\n", args.root)
    except (ValueError, OSError, RecursionError):
        print("Invalid DEV replay or report path", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
