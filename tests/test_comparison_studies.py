"""Local R10 protocols with deterministic receipts and no model access."""

import pytest

from venom_module_cooperation_lab.errors import LabError
from venom_module_cooperation_lab.language import channel
from venom_module_cooperation_lab.language.comparison_studies import decision, matrices

MODELS = ["one", "two"]


def _snapshot(batch):
    steps = batch.steps(identities={m: {} for m in MODELS})
    if batch.w2_seed is None:
        report = dict(
            rows=[
                dict(case=s["case"], variant=s["variant"], understood=True, passed=True)
                for s in steps
                if s["role"] == "B2"
            ]
        )
    else:
        results = {}
        for step in steps:
            text = "49 1 1" if step.get("judge") == "one" else "50 1 1"
            receipt = dict(text=text, input_tokens=8, output_tokens=2, error=None)
            results[step["id"]] = dict(**receipt, original=channel.score(step, receipt))
        report = channel.report(steps, results)
    return dict(
        config=batch.config(),
        status="completed",
        done=len(steps),
        calls=len(steps),
        report=report,
    )


@pytest.mark.parametrize(
    ("goal", "calls", "units", "key"),
    [
        ("channel", 90, 9, "reference"),
        ("laws", 68, 34, "over_refusal"),
        ("turing", 64, 32, "pairs_complete"),
        ("live", 64, 12, "ai_5"),
    ],
)
def test_local_snapshot(goal, calls, units, key):
    snapshots = [_snapshot(b) for b in matrices(goal, MODELS)]
    assert sum(s["calls"] for s in snapshots) == calls
    result = decision(goal, MODELS, snapshots)
    assert result["recommendation"] == "descriptive"
    assert result["limitation"] == goal
    scores = {m["key"]: (m["first"], m["second"]) for m in result["metrics"]}
    assert scores["planned"] == (units, units)
    assert key in scores
    if goal == "live":
        assert "tokens" not in scores
        for n in (1, 3, 5):
            assert scores[f"ai_{n}"] == (4, 0)
    else:
        assert scores["tokens"] == (5 * calls, 5 * calls)
    snapshots[0]["report"]["complete"] = False
    assert decision(goal, MODELS, snapshots)["recommendation"] == "insufficient"


def test_exchange_requires_paired_correct_read_and_patch():
    snapshots = [_snapshot(b) for b in matrices("exchange", MODELS)]

    def verdict():
        return decision("exchange", MODELS, snapshots)["recommendation"]

    assert sum(s["calls"] for s in snapshots) == 28
    assert verdict() == "tie"
    a, b = (s["report"]["rows"] for s in snapshots)
    a[0]["understood"] = False
    assert verdict() == "second"
    b[1]["passed"] = False
    assert verdict() == "descriptive"
    a[0]["understood"] = True
    assert verdict() == "first"
    second = b[1]
    b[1] = b[0]
    assert verdict() == "insufficient"
    b[1] = second
    assert verdict() == "first"
    snapshots.reverse()
    assert verdict() == "insufficient"
    snapshots.clear()
    assert verdict() == "insufficient"


@pytest.mark.parametrize(
    ("goal", "models"), [("channel", ["a", "a"]), ("unknown", MODELS)]
)
def test_invalid_study(goal, models):
    with pytest.raises(LabError, match="invalid_language_matrix"):
        matrices(goal, models)
