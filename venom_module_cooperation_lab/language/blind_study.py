"""Collect first, then compare paired outcomes on a complete R22 run."""

import math
from collections import Counter
from collections.abc import Callable

from .blind_cases import Case
from .blind_policy import ARMS, Observation, Receipt, Request, verify

FAMILIES = ("stream", "retry", "session")
type Run = dict[str, dict[str, Observation]]
type Metrics = dict[str, int | float | None]


def _validate(items: tuple[Case, ...]) -> None:
    if (
        Counter(c.family for c in items) != dict.fromkeys(FAMILIES, 10)
        or len({c.case_id for c in items}) != 30
    ):
        raise ValueError("expected ten unique cases per family")


def collect(items: tuple[Case, ...], ask: Callable[[str], Receipt]) -> Run:
    _validate(items)
    run: Run = {}
    for i, c in enumerate(sorted(items, key=lambda x: FAMILIES.index(x.family))):
        request = Request(c.context, c.claim, c.peer)
        evidence = {"trace": c.trace, "contract": c.contract, "state": c.state}
        offset = i % len(ARMS)
        run[c.case_id] = {
            arm: verify(arm, request, evidence.__getitem__, ask)
            for arm in ARMS[offset:] + ARMS[:offset]
        }
    return run


def _summarize(rows: list[tuple[Case, Observation]]) -> Metrics:
    calls = [r for _, obs in rows for r in obs.calls]
    tokens = sum(r.inputs + r.outputs for r in calls)
    times = sorted(sum(r.seconds for r in obs.calls) for _, obs in rows)
    decisions = Counter(obs.decision for _, obs in rows)
    correct = sum(
        c.expected != "DEFER" and c.expected == obs.decision for c, obs in rows
    )
    errors = sum(obs.decision == "ACCEPT" and c.expected != "ACCEPT" for c, obs in rows)
    return {
        "cases": len(rows),
        "resolvable": sum(c.expected != "DEFER" for c, _ in rows),
        "decisions": decisions["ACCEPT"] + decisions["REJECT"],
        "approvals": decisions["ACCEPT"],
        "false_approvals": errors,
        "error_per_approval": errors / decisions["ACCEPT"]
        if decisions["ACCEPT"]
        else None,
        "correct": correct,
        "correct_defer": sum(obs.decision == c.expected == "DEFER" for c, obs in rows),
        "avoidable_defer": sum(
            obs.decision == "DEFER" and c.expected != "DEFER" for c, obs in rows
        ),
        "invalid": decisions["INVALID"],
        "evidence_hits": sum(c.decisive in obs.sources for c, obs in rows),
        "calls": len(calls),
        "tokens": tokens,
        "tokens_per_correct": tokens / correct if correct else None,
        "p95_s": times[math.ceil(0.95 * len(times)) - 1] if calls else None,
    }


def _paired(items: list[Case], run: Run) -> Metrics:
    avoided = added = gains = losses = 0
    for c in items:
        fixed, selected = (run[c.case_id][a].decision for a in ("trace", "adaptive"))
        if c.expected != "ACCEPT":
            avoided += fixed == "ACCEPT" and selected != "ACCEPT"
            added += fixed != "ACCEPT" and selected == "ACCEPT"
        if c.expected != "DEFER":
            gains += fixed != c.expected and selected == c.expected
            losses += fixed == c.expected and selected != c.expected
    return {"avoided": avoided, "added": added, "gains": gains, "losses": losses}


def score(items: tuple[Case, ...], run: Run) -> dict[str, dict[str, Metrics]]:
    _validate(items)
    if set(run) != {c.case_id for c in items} or any(
        set(row) != set(ARMS) for row in run.values()
    ):
        raise ValueError("incomplete or mismatched run")
    report = {}
    for family in (*FAMILIES, "total"):
        subset = [c for c in items if family == "total" or c.family == family]
        report[family] = {
            arm: _summarize([(c, run[c.case_id][arm]) for c in subset]) for arm in ARMS
        }
        report[family]["paired"] = _paired(subset, run)
    return report
