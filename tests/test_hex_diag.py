from venom_module_cooperation_lab.language import hex_diag


def test_independent_paired_hex_inputs():
    steps = hex_diag.schedule("gemma")
    assert len(steps) == len({s["id"] for s in steps}) == 12
    assert steps == hex_diag.schedule("gemma")
    for step in steps:
        assert not step["source"]
        assert step["protocol"] == hex_diag.PROTOCOL
        prompt = hex_diag.render(step)
        assert prompt == hex_diag.render(dict(step, key="unused"))
        assert prompt.endswith("\nInput:\n" + step["payload"])
        if step["role"] == "A":
            plain = step["payload"]
            assert bytes.fromhex(step["key"]).decode() == plain
            response = step["key"].upper()
        else:
            plain = bytes.fromhex(step["payload"]).decode()
            response = plain
        assert plain.isascii() == (step["variant"] == "ascii")
        assert hex_diag.score(step, {"text": response})["passed"]
        assert not hex_diag.score(step, {"text": "wrong"})["passed"]
        failed = hex_diag.score(step, {"text": response, "error": "timeout"})
        assert failed["issue"] == "timeout"
        assert not failed["passed"]


def test_hex_grading_and_partial_report():
    steps = hex_diag.schedule("gemma")
    a, b = steps[:2]
    for invalid in ("0x41", "4", "4 1", "４１", ""):
        assert hex_diag.score(a, {"text": invalid})["issue"] == "invalid_format"
    assert hex_diag.score(a, {"text": "42"})["issue"] == "incorrect"
    for wrong in ("a", "A\nB", "`A`"):
        assert not hex_diag.score(b, {"text": wrong})["passed"]
    assert hex_diag.report(steps, {})["actual_tokens"] is None
    results = {}
    for step in steps:
        row = dict(text=step["key"], input_tokens=8, output_tokens=2)
        results[step["id"]] = dict(**row, original=hex_diag.score(step, row))
    report = hex_diag.report(steps, results)
    assert report["complete"]
    assert report["actual_tokens"] == 120
    assert len(report["hex_diagnostic"]) == 4
    for group in report["hex_diagnostic"]:
        assert group["scorable"] == group["passed"] == group["planned"] == 3
        assert group["tokens"] == 30
    results.pop(a["id"])
    results[b["id"]]["output_tokens"] = None
    partial = hex_diag.report(steps, results)
    assert not partial["complete"]
    assert partial["actual_tokens"] is None
    assert partial["hex_diagnostic"][0]["attempted"] == 2
