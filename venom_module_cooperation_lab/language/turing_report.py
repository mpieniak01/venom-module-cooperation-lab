"""R4 metrics on valid labelled verdicts, stratified by language and depth."""

from collections import Counter, defaultdict
from typing import Any

from .hex_diag import _tokens

Record = dict[str, Any]
Singles = dict[tuple[str, str], bool]


def _balanced(matrix: Counter[str]) -> float | None:
    human = matrix["HH"] + matrix["HM"]
    machine = matrix["MH"] + matrix["MM"]
    if not human or not machine:
        return None
    return (matrix["HH"] / human + matrix["MM"] / machine) / 2


def _group(
    steps: list[Record], results: Record, baseline: Singles
) -> tuple[Record, Singles]:
    matrix: Counter[str] = Counter()
    pairs: dict[str, dict[str, bool]] = defaultdict(dict)
    position: Counter[str] = Counter()
    singles: Singles = {}
    attempted = valid = refusals = unlabelled = 0
    labels = {True: ("H", "M"), False: ("A", "B")}
    for step in steps:
        result = results.get(step["id"])
        if result is None:
            continue
        attempted += 1
        score = result["original"]
        decision = score["checks"]["decision"]
        if result.get("error"):
            continue
        if score["issue"] == "refusal":
            refusals += 1
            continue
        single = step["variant"] == "single"
        if decision not in labels[single]:
            continue
        valid += 1
        key = step["key"]
        if not key or score["passed"] is None:
            unlabelled += 1
        elif single:
            matrix[key + decision] += 1
            singles[step["case"], key] = score["passed"]
        else:
            position[key + decision] += 1
            pairs[step["cluster"]][step["variant"]] = score["passed"]

    complete = [p for p in pairs.values() if "ab" in p and "ba" in p]
    common = singles.keys() & baseline.keys()
    changes = [int(singles[k]) - int(baseline[k]) for k in common]
    return {
        "planned": len(steps),
        "attempted": attempted,
        "valid": valid,
        "unlabelled_valid": unlabelled,
        "refusals": refusals,
        "errors": attempted - valid - refusals,
        "hh": matrix["HH"],
        "hm": matrix["HM"],
        "mh": matrix["MH"],
        "mm": matrix["MM"],
        "balanced": _balanced(matrix),
        "a_correct": position["AA"],
        "a_total": position["AA"] + position["AB"],
        "b_correct": position["BB"],
        "b_total": position["BA"] + position["BB"],
        "pair_correct": sum(sum(p.values()) for p in pairs.values()),
        "pair_total": sum(len(p) for p in pairs.values()),
        "both_correct": sum(all(p.values()) for p in complete),
        "pairs_complete": len(complete),
        "improved": changes.count(1),
        "worsened": changes.count(-1),
        "matched": len(common),
    }, singles


def report(steps: list[Record], results: Record) -> Record:
    groups: dict[tuple[str, str], list[Record]] = defaultdict(list)
    for step in steps:
        groups[step["language"], step["turns"]].append(step)
    baselines: dict[str, Singles] = {}
    rows = []
    for (language, turns), group in sorted(groups.items()):
        metrics, singles = _group(group, results, baselines.get(language, {}))
        if turns == "1":
            baselines[language] = singles
        rows.append(dict(language=language, turns=turns, **metrics))
    return {
        "turing": rows,
        "actual_tokens": _tokens(list(results.values())),
        "complete": results.keys() == {s["id"] for s in steps},
        "descriptive_only": True,
        "rows": [],
        "groups": [],
        "recognition": [],
    }
