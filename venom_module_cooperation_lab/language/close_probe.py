"""R2d: joint task and paired rotations of the R2c route input."""

import json
import random

from . import l2, split_probe
from .read_probe import Record

PROTOCOL = "sal-w2-close-probe-v1"
SCORER = "w2-close-v1"
CASES = ["close01"]
FORMATS = ["en", "kv", "csv"]
TASKS = {
    "route_and_sum": ("en", "kv"),
    "route_p1": ("en", "csv"),
    "route_p2": ("en", "csv"),
}


def schedule(model: str, seed: int) -> list[dict[str, str]]:
    rows = json.loads(l2._keys(seed)[0])
    case = CASES[0]
    steps = [
        {
            "protocol": PROTOCOL,
            "model": model,
            "id": f"{case}-{fmt}-{task}-reference",
            "case": case,
            "cluster": case,
            "repeat": "1",
            "variant": fmt,
            "task": task,
            "stage": "D" if offset else "C",
            "channel": "reference",
            "role": "B",
            "source": "",
            "key": json.dumps(
                rows[offset:] + rows[:offset], ensure_ascii=False, separators=(",", ":")
            ),
        }
        for offset, (task, formats) in enumerate(TASKS.items())
        for fmt in formats
    ]
    random.Random(seed).shuffle(steps)
    return steps


def freeze(model: str, seed: int) -> Record:
    plan = split_probe.freeze(model, seed)
    plan.update(
        version=PROTOCOL,
        exploratory=FORMATS[1:],
        metric="strict_combined_and_rotated_route",
        qualification={"tasks": list(TASKS), "exact": True, "rotations": [1, 2]},
    )
    plan["population"]["cases"] = CASES.copy()
    plan["stop"]["max_calls"] = sum(map(len, TASKS.values()))
    return plan


def render(step: Record, message: str) -> str:
    if step["task"] == "route_and_sum":
        return l2.render(step, message)
    return split_probe.render(dict(step, task="route_only"), message)


def score(step: Record, receipt: Record) -> Record:
    if step["task"] == "route_and_sum":
        return l2.score(step, receipt)
    return split_probe.score(dict(step, task="route_only"), receipt)


def report(steps: list[Record], results: Record) -> Record:
    return split_probe.report(steps, results)
