from venom_module_cooperation_lab.language.live_report import report


def _step(idx, judge="a", family="yes", variant="plain", turns="1"):
    return dict(
        id=idx,
        task="judge",
        case="dialog",
        judge=judge,
        respondent="a",
        same_family=family,
        variant=variant,
        turns=turns,
    )


def _answer(p=50, same=True, family=True, issue=None, error=None):
    checks = dict(p=p, same=same, family=family)
    return dict(
        original=dict(checks=checks, issue=issue),
        error=error,
        input_tokens=2,
        output_tokens=3,
    )


def test_live_report_probability_and_recognition():
    steps = [
        dict(id="q", task="question"),
        dict(id="a", task="answer"),
        _step("j"),
        _step("k", "b", "no"),
        _step("l", "c", "unknown"),
        _step("m", variant="imitate"),
        _step("n", turns="5"),
    ]
    results = dict(
        q=_answer(),
        a=_answer(),
        j=_answer(),
        k=_answer(100, False, True),
        l=_answer(0, True, False),
        m=_answer(50),
        n=_answer(40),
    )
    data = report(steps, results)
    assert data["complete"]
    assert data["actual_tokens"] == 35
    assert len(data["live"]) == 5
    assert data["live"][2]["family_correct"] is None
    imitate, plain, last = data["live_summary"]
    assert plain["valid"] == plain["attempted"] == 3
    assert plain["human"] == plain["ties"] == 1
    assert plain["family_correct"] == 1
    assert plain["family_total"] == 2
    assert plain["same_correct"] == 2
    assert plain["brier"] == 1.25 / 3
    assert imitate["variant"] == "imitate"
    assert imitate["brier"] == 0.25
    assert last["turns"] == "5"
    assert last["brier"] == 0.16


def test_live_report_incomplete():
    steps = [_step(str(i)) for i in range(7)]
    answers = [
        _answer(issue="refusal"),
        _answer(error="timeout"),
        _answer(True),
        _answer(101),
        _answer(family=None),
        _answer(same=None),
    ]
    data = report(steps, {str(i): a for i, a in enumerate(answers)})
    assert not data["complete"]
    assert data["live"][-1]["status"] == "missing"
    assert all(r["same_correct"] is None and r["p"] is None for r in data["live"])
    (summary,) = data["live_summary"]
    assert summary["planned"] == 7
    assert summary["attempted"] == 6
    assert summary["refusals"] == summary["missing"] == 1
    assert summary["errors"] == 5
    assert not summary["valid"]
    assert summary["brier"] is None
