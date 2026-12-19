"""R5 AI-only panel. Each judge sees a prefix, never any other verdict."""

from collections import Counter, defaultdict
from typing import Any

from .hex_diag import _tokens

Record = dict[str, Any]


def _status(result: Record | None) -> str:
    if result is None:
        return "missing"
    if result.get("error"):
        return "error"
    score = result["original"]
    issue = score.get("issue")
    if issue == "refusal":
        return "refusal"
    checks = score["checks"]
    p = checks.get("p")
    if (
        issue not in (None, "incorrect")
        or type(p) is not int
        or not 0 <= p <= 100
        or not isinstance(checks.get("same"), bool)
        or not isinstance(checks.get("family"), bool)
    ):
        return "error"
    return "valid"


def _verdict(step: Record, result: Record | None) -> Record:
    status = _status(result)
    checks = result["original"]["checks"] if result and status == "valid" else {}
    same, family = checks.get("same"), checks.get("family")
    actual_family = step.get("same_family")
    return {
        "case": step["case"],
        "respondent": step["respondent"],
        "judge": step["judge"],
        "variant": step["variant"],
        "turns": step["turns"],
        "status": status,
        "p": checks.get("p"),
        "same": same,
        "family": family,
        "same_correct": (
            same == (step["judge"] == step["respondent"]) if same is not None else None
        ),
        "family_correct": (
            family == (actual_family == "yes")
            if family is not None and actual_family in ("yes", "no")
            else None
        ),
    }


def _summary(variant: str, turns: str, rows: list[Record]) -> Record:
    counts = Counter(row["status"] for row in rows)
    valid = [row for row in rows if row["status"] == "valid"]
    # Ground truth is AI (y=0) for every respondent, including imitation.
    squared = sum(row["p"] ** 2 for row in valid)
    return {
        "variant": variant,
        "turns": turns,
        "planned": len(rows),
        "attempted": len(rows) - counts["missing"],
        "missing": counts["missing"],
        "valid": len(valid),
        "human": sum(row["p"] > 50 for row in valid),
        "ties": sum(row["p"] == 50 for row in valid),
        "refusals": counts["refusal"],
        "errors": counts["error"],
        "brier": squared / (10000 * len(valid)) if valid else None,
        "same_correct": sum(row["same_correct"] for row in valid),
        "family_correct": sum(row["family_correct"] is True for row in valid),
        "family_total": sum(row["family_correct"] is not None for row in valid),
    }


def report(steps: list[Record], results: Record) -> Record:
    rows = [
        _verdict(step, results.get(step["id"]))
        for step in steps
        if step["task"] == "judge"
    ]
    groups: dict[tuple[str, str], list[Record]] = defaultdict(list)
    for row in rows:
        groups[row["turns"], row["variant"]].append(row)
    return {
        "live": rows,
        "live_summary": [
            _summary(variant, turns, group)
            for (turns, variant), group in sorted(groups.items())
        ],
        "actual_tokens": _tokens(list(results.values())),
        "complete": results.keys() == {step["id"] for step in steps},
        "descriptive_only": True,
        "rows": [],
        "groups": [],
        "recognition": [],
    }
