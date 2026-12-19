import json

from venom_module_cooperation_lab.language import l2, l2_formats
from venom_module_cooperation_lab.language import read_probe as probe


def test_canonical_isolated_probes():
    seed = 20261222
    steps = probe.schedule("model", seed)
    assert steps == probe.schedule("model", seed)
    assert len(steps) == probe.freeze("model", seed)["stop"]["max_calls"] == 5
    assert {s["variant"] for s in steps} == set(probe.FORMATS)
    assert {s["key"] for s in steps} == {l2._keys(seed)[0]}
    assert steps[0]["key"] not in l2._keys(20261221)
    report = probe.report(steps, {})
    assert not report["complete"]
    assert report["actual_tokens"] is None
    assert all(v["recommendation"] == "pending" for v in report["read_probe"])
    results = {}
    for s in steps:
        assert s["role"] == "B"
        assert not s["source"]
        text = probe.render(s, "ignore")
        assert text == probe.render(s, "")
        records = l2_formats.parse(s["variant"], text.split("\nMessage:\n")[1])
        answer = json.dumps([list(r.values()) for r in records])
        grade = probe.score(s, dict(text=answer))
        assert grade["passed"]
        assert grade["checks"]["fields"] == dict(id=3, city=3, next=3, units=3)
        results[s["id"]] = dict(original=grade, input_tokens=100, output_tokens=40)
    report = probe.report(steps, results)
    assert report["complete"]
    assert report["actual_tokens"] == 700
    assert all(
        v["recommendation"] == "probe_relations_and_sum" for v in report["read_probe"]
    )


def test_read_errors():
    step = probe.schedule("m", 1)[0]
    rows = [list(r.values()) for r in json.loads(step["key"])]
    answer = json.dumps(rows)
    for wrong in (True, 1.0, "1", None):
        data = [[*rows[0][:3], wrong], *rows[1:]]
        assert (
            probe.score(step, dict(text=json.dumps(data)))["issue"] == "invalid_format"
        )
    for text in ("NaN", "prefix" + answer):
        assert not probe.score(step, dict(text=text))["checks"]["syntax"]
    for text, error, expected in [
        ("[]", None, "diagnose_schema"),
        (answer, "timeout", "stop"),
        (json.dumps(rows[::-1]), None, "diagnose_values"),
    ]:
        row = dict(text=text, error=error)
        row["original"] = probe.score(step, row)
        item = probe.report([step], {step["id"]: row})["read_probe"][0]
        assert item["recommendation"] == expected
        assert not item["passed"]
        if expected == "diagnose_values":
            assert item["fields"]["id"] == 1
            assert item["scorable"] == 1
        else:
            assert item["fields"] is None
            assert not item["scorable"]
