"""Shared W1 protocol, without providers or persisted archives."""

import pytest
from pydantic import ValidationError

from venom_module_cooperation_lab.language.research import freeze, outcome

SPEC = dict(
    hypothesis="B improves success by 25 pp",
    baseline="a",
    candidate="b",
    direction="at_least",
    threshold_pp=25,
    min_cases=2,
    development_cases=["dev"],
    excluded_cases=["skip"],
)
ROWS = [
    dict(
        case=case,
        model=model,
        variant=variant,
        role="B2",
        passed=variant == "b" and case in ("x", "dev", "skip") and model == "1",
    )
    for case in ("dev", "skip", "x", "y")
    for model in ("1", "2")
    for variant in ("a", "b")
]


def plan(**changes):
    return freeze(ROWS, ["1", "2"], {**SPEC, **changes}, policy="strict")


@pytest.mark.parametrize(
    "changes",
    [
        {"min_cases": 3},
        {"excluded_cases": ["dev"]},
        {"development_cases": ["unknown"]},
        {"excluded_cases": ["x", "x"]},
        {"max_calls": 17},
        {"baseline": "b"},
        {"candidate": "missing"},
    ],
)
def test_invalid_plan(changes):
    with pytest.raises(ValueError):
        plan(**changes)


@pytest.mark.parametrize(
    "changes",
    [
        {"threshold_pp": float("nan")},
        {"metric": "cost"},
        {"hypothesis": " "},
        {"max_calls": 0},
    ],
)
def test_invalid_input(changes):
    with pytest.raises(ValidationError):
        plan(**changes)


def evaluate(rows, **changes):
    return outcome(plan(**changes), rows, completed=True, errors=0, done=len(rows))


def test_equal_weight_by_case_and_inclusive_threshold():
    assert plan()["planned_pairs"] == 4
    assert evaluate(ROWS) == dict(
        metric="b2_delta_pp", cases=2, value=25, criterion_met=True
    )
    assert evaluate(ROWS, threshold_pp=26)["criterion_met"] is False
    assert (
        evaluate(ROWS, direction="at_most", threshold_pp=24)["criterion_met"] is False
    )
    assert evaluate(ROWS, baseline="b", candidate="a")["value"] == -25


def test_partial_or_mismatched_results():
    assert evaluate(ROWS[:-1])["criterion_met"] is None
    changed = [*ROWS[:-1], {**ROWS[-1], "model": "1"}]
    assert evaluate(changed)["value"] is None
    assert (
        outcome(plan(), ROWS, completed=False, errors=0, done=len(ROWS))[
            "criterion_met"
        ]
        is None
    )
