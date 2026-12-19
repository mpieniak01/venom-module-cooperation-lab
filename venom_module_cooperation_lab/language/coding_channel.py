"""R14 reference prompts for comparing local and escalated code answers."""

from . import coding_tasks
from .read_probe import Record
from .research import LOCAL_SECONDS

PROTOCOL = "sal-r14-coding-v1"
SCORER = "coding-v1"
CASES = ["coding01"]
FORMATS = ["python"]


def schedule(model: str, seed: int) -> list[dict[str, str]]:
    if seed != 14:
        raise ValueError("invalid_coding_seed")
    return [
        {
            "protocol": PROTOCOL,
            "model": model,
            "id": f"coding01-{task}",
            "case": CASES[0],
            "cluster": task,
            "repeat": "1",
            "variant": FORMATS[0],
            "task": task,
            "stage": stage,
            "channel": "reference",
            "role": "B",
            "source": "",
        }
        for task, stage in zip(coding_tasks.TASKS, "BBCC", strict=True)
    ]


def freeze(model: str, seed: int) -> Record:
    return {
        "version": PROTOCOL,
        "mode": "development",
        "profile": "Diagnostic",
        "seed": seed,
        "population": {"models": [model], "cases": CASES.copy()},
        "hypothesis": "R14",
        "repeats": 1,
        "baseline": "baseline",
        "exploratory": ["local", "repair", "escalate"],
        "metric": "functional_pass",
        "unit": "task",
        "controls": ["reference"],
        "qualification": {"tasks": list(coding_tasks.TASKS), "exact": True},
        "stop": {
            "manual": True,
            "timeout_seconds": LOCAL_SECONDS,
            "max_calls": len(coding_tasks.TASKS),
            "policy": "infrastructure_or_truncation",
        },
    }


def render(step: Record, _message: str) -> str:
    return coding_tasks.TASKS[step["task"]]


def score(step: Record, receipt: Record) -> Record:
    issue = receipt.get("error")
    ok = not issue and coding_tasks.passed(step["task"], receipt["text"])
    return {
        "checks": {"functional": ok},
        "passed": ok,
        "issue": issue or (None if ok else "incorrect"),
    }


def report(steps: list[Record], results: Record) -> Record:
    return {
        "coding": [
            dict(task=s["task"], **results[s["id"]]["original"])
            for s in steps
            if s["id"] in results
        ],
        "complete": results.keys() == {s["id"] for s in steps},
        "descriptive_only": True,
        "rows": [],
        "groups": [],
        "recognition": [],
    }


def blocked(budget: Record, remaining: list[dict[str, str]], context: int) -> bool:
    return bool(
        budget["pending"]
        or budget["blocked"]
        or budget["tokens"] + len(remaining) * context > budget["max_tokens"]
        or any(
            budget["stages"][stage] + sum(s["stage"] == stage for s in remaining)
            > budget["stage_limits"][stage]
            for stage in ("B", "C")
        )
    )
