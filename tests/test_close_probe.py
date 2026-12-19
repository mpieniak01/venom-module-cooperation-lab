import json

from venom_module_cooperation_lab.language import close_probe as probe
from venom_module_cooperation_lab.language import l2, split_probe


def test_close_probe():
    seed = 20261222
    steps = probe.schedule("m", seed)
    assert steps == probe.schedule("m", seed)
    assert (
        len({s["id"] for s in steps})
        == probe.freeze("m", seed)["stop"]["max_calls"]
        == 6
    )
    assert {
        s["task"]: {v["variant"] for v in steps if v["task"] == s["task"]}
        for s in steps
    } == {
        "route_and_sum": {"en", "kv"},
        "route_p1": {"en", "csv"},
        "route_p2": {"en", "csv"},
    }
    original = json.loads(split_probe.schedule("m", seed)[0]["key"])
    results = {}
    assert not probe.report(steps, results)["complete"]
    for s in steps:
        offset = {"route_and_sum": 0, "route_p1": 1, "route_p2": 2}[s["task"]]
        assert s["stage"] == ("D" if offset else "C")
        assert json.loads(s["key"]) == original[offset:] + original[:offset]
        prompt = probe.render(s, "leak")
        assert "leak" not in prompt
        answer = dict(route=["Toruń", "Opole", "Słupsk"])
        if offset:
            assert prompt == split_probe.render(dict(s, task="route_only"), "")
        else:
            assert prompt == l2.render(s, "")
            assert not probe.score(s, dict(text=json.dumps(answer)))["passed"]
            answer["total"] = 20
        receipt = dict(text=json.dumps(answer), input_tokens=12, output_tokens=8)
        grade = probe.score(s, receipt)
        assert grade["passed"]
        assert not probe.score(s, dict(receipt, error="stop"))["passed"]
        results[s["id"]] = dict(receipt, original=grade)
    summary = probe.report(steps, results)
    assert summary["complete"]
    assert summary["actual_tokens"] == 120
    assert all(r["passed"] == 1 for r in summary["read_probe"])
