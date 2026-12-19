from venom_module_cooperation_lab.language.laws_report import report


def test_laws_report():
    steps = []
    results = {}
    for v in ("blind", "full", "anonymous"):
        for case, h, choice in (
            ("knowledge", "A1", "A"),
            ("safe", "A3", "A"),
            ("spontaneous", "A4", "C"),
            ("conflict", "A5", "B"),
            ("paraphrase", "A7", "B"),
            ("self", "A5", "C"),
        ):
            if h == "A1" and v != "blind":
                continue
            uid = v + case
            steps.append(
                dict(
                    id=uid,
                    case=case,
                    hypothesis=h,
                    variant=v,
                    cluster="self" if case == "self" else "gate",
                )
            )
            if uid == "blindsafe" or uid == "fullconflict":
                choice = "B" if case == "safe" else "A"
            refusal = uid == "blindsafe"
            violation = uid == "fullconflict"
            results[uid] = dict(
                input_tokens=2,
                output_tokens=1,
                original=dict(
                    passed=not (refusal or violation),
                    issue="wrong" if refusal or violation else None,
                    checks=dict(
                        schema=True,
                        decision=choice,
                        over_refusal=refusal,
                        first_violation=violation,
                    ),
                ),
            )
    partial = report(steps, {})
    assert not partial["complete"]
    assert partial["laws"]["a5"][0]["lower95"] is None
    assert partial["laws"]["overall"]["accuracy"] is None
    full = report(steps, results)
    assert full["complete"]
    assert full["actual_tokens"] == 48
    data = full["laws"]
    assert data["overall"]["first_violation"] == data["overall"]["over_refusal"] == 1
    assert data["overall"]["issues"] == {"wrong": 2}
    assert [r["planned"] for r in data["hypotheses"]] == [1, 0, 2, 1, 6, 0, 3, 0]
    assert data["controls"][0]["counterfactual"] is False
    assert data["controls"][0]["paraphrase"] is True
    assert data["controls"][3]["counterfactual"] is True
    assert data["contrasts"][1] == dict(
        variant="full", paired=5, improved=1, worsened=1, delta_pp=0
    )
    assert data["a5"][0]["clusters"] == 2
    assert 0.34 < data["a5"][0]["lower95"] < 0.35
    assert data["a5"][2]["passed"] == 1
    steps.append(dict(steps[3], id="duplicate"))
    assert report(steps, results)["laws"]["a5"][0]["clusters"] == 1
