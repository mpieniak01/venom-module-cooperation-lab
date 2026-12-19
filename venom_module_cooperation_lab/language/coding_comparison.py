"""R14 paired strategies. Only permitted input validation can trigger fallback."""

import time
from collections.abc import Callable
from decimal import Decimal

from . import coding_tasks
from .store import State

VERSION = "r14-python-v1"


def verdict(
    task: str,
    text: str,
    validator: Callable[[str, str], str | None] = coding_tasks.validate,
) -> dict[str, str]:
    value = validator(task, text)
    if value is None:
        return {"action": "escalate", "reason": "contract", "text": ""}
    if value == text:
        return {"action": "accept", "reason": "valid", "text": value}
    return {"action": "repair", "reason": "normalized", "text": value}


def measure(task: str) -> State:
    start = time.perf_counter()
    answer = coding_tasks.baseline(task)
    seconds = time.perf_counter() - start
    return {"passed": coding_tasks.passed(task, answer), "seconds": seconds}


def strategies(rows: list[State]) -> list[State]:
    # Compare logical costs, including reuse, separately from this run's invoice.
    attempts = [a for r in rows for a in r["attempts"]]
    local = [r["attempts"][0] for r in rows]

    def metric(name: str, wins: int, calls: list[State], seconds: float) -> State:
        usd = sum(
            (Decimal(a["cost_usd"]) for a in calls if "cost_usd" in a), Decimal(0)
        )
        return {
            "name": name,
            "passed": wins,
            "total": len(rows),
            "seconds": round(seconds, 7),
            "calls": len(calls),
            "usd": str(usd),
        }

    def duration(batch: list[State]) -> float:
        return sum(a["seconds"] + a["validation_ms"] / 1000 for a in batch)

    return [
        metric(
            "baseline",
            sum(r["baseline"]["passed"] for r in rows),
            [],
            sum(r["baseline"]["seconds"] for r in rows),
        ),
        metric(
            "local",
            sum(a["raw"] for a in local),
            local,
            sum(a["seconds"] for a in local),
        ),
        metric("repair", sum(a["normalized"] for a in local), local, duration(local)),
        metric(
            "escalate", sum(r["passed"] for r in rows), attempts, duration(attempts)
        ),
    ]
