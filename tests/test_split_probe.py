import json

from venom_module_cooperation_lab.language import l2, read_probe
from venom_module_cooperation_lab.language import split_probe as probe


def test_split_probe():
    seed = 20261222
    steps = probe.schedule("m", seed)
    assert (
        len({s["id"] for s in steps})
        == probe.freeze("m", seed)["stop"]["max_calls"]
        == 6
    )
    assert {s["key"] for s in steps} == {read_probe.schedule("m", seed)[0]["key"]}
    assert not probe.report(steps, {})["complete"]
    results = {}
    for step in steps:
        prompt = probe.render(step, "leak")
        assert "leak" not in prompt
        assert prompt.endswith(l2.reference(step))
        route = step["task"] == "route_only"
        assert ('"route"' in prompt) == route
        assert ('"total"' in prompt) != route
        text = json.dumps(
            {"route": ["Toruń", "Opole", "Słupsk"]} if route else {"total": 20}
        )
        receipt = dict(text=text, input_tokens=20, output_tokens=10)
        grade = probe.score(step, receipt)
        assert grade["passed"]
        results[step["id"]] = dict(**receipt, original=grade)
        assert not probe.score(step, dict(receipt, error="stop"))["passed"]
        for invalid in (
            "",
            '{"total":20,"total":20}',
            '{"total":20.0}',
            '{"total":true}',
            '{"route":[]}',
            '{"total":21}',
            '{"route":["a","b","c"]}',
        ):
            assert not probe.score(step, dict(text=invalid))["passed"]
    summary = probe.report(steps, results)
    assert summary["complete"]
    assert summary["actual_tokens"] == 180
    assert all(g["scorable"] == g["passed"] == 1 for g in summary["read_probe"])
