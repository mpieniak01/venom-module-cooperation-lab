import json

import pytest

from venom_module_cooperation_lab.language.cases import CASES
from venom_module_cooperation_lab.language.protocol import (
    VARIANTS,
    plan,
    prompt,
    report,
)

PILOT = ["stream", "profile", "omni", "attention", "host", "smoke"]
MODELS = ["opaque/a", "opaque:b"]


def _results(steps):
    texts = {
        "A": '{"text":true}',
        "B1": "now replace placeholder",
        "B2": "render text generating",
    }
    return {
        s["id"]: {
            "text": texts[s["role"]],
            "input_tokens": 10,
            "output_tokens": 5,
            "seconds": 2.0,
            "error": None,
        }
        for s in steps
    }


def test_pilot_shape():
    args = MODELS, PILOT, list(VARIANTS[:6])
    steps = plan(*args)
    assert steps == plan(*args)
    assert len(steps) == len({s["id"] for s in steps}) == 336
    assert sum(s["role"] == "A" for s in steps) == 48
    summary = report(steps, _results(steps))
    assert len(summary["rows"]) == 144
    assert summary["messages_evaluated"] == 48
    assert len(summary["groups"]) == 24
    json.dumps(summary, allow_nan=False)


@pytest.mark.parametrize(
    "models,cases,variants",
    [
        ([], ["stream"], ["free"]),
        (["x", "x"], ["stream"], ["json"]),
        (MODELS, ["bad"], ["free"]),
        (MODELS, ["stream"], ["bad"]),
    ],
)
def test_bad_plan(models, cases, variants):
    with pytest.raises(ValueError):
        plan(models, cases, variants)


def test_blind_readers():
    steps = plan(
        MODELS,
        PILOT,
        [
            v
            for v in VARIANTS
            if v != "hybrid_toon" and not v.startswith(("paired_", "bench_"))
        ],
    )
    raw = "  message #123\n\n"
    for s in steps:
        content = prompt(s, raw)
        case = CASES[s["case"]]
        assert len(content.encode()) < 5000
        assert s["model"] not in content
        if s["role"] == "A":
            assert (case.requirement in content) == (s["variant"] != "recognition")
            assert case.code not in content
        else:
            assert case.code in content
            assert (case.requirement in content) == (s["variant"] == "full")
            assert content.endswith(raw) == bool(s["source"])
            assert (case.interpret_instruction in content) == (s["role"] == "B1")
            assert (case.patch_instruction in content) == (s["role"] == "B2")
    for role in ("B1", "B2"):
        assert (
            len(
                {
                    prompt(s, raw)
                    for s in steps
                    if s["role"] == role and s["source"] and s["case"] == "stream"
                }
            )
            == 1
        )


def test_replay_costs_and_transfer():
    steps = plan(MODELS, ["stream"], ["free", "pl", "recognition", "full", "none"])
    results = _results(steps)
    for s in steps:
        if s["variant"] == "pl":
            results[s["id"]]["input_tokens"] = 25
    out = report(steps, results)
    assert len(out["recognition"]) == 2
    assert out["actual_tokens"] == len(steps) * 15 + 10 * 15
    assert out["understood_by_all"] == 4
    for g in out["groups"]:
        assert g["passed"] == g["understood"] == g["count"] == 1
        assert g["savings_vs_en"] is None
        if g["variant"] == "free":
            assert g["tokens"] == g["tokens_per_pass"] == 30
            assert g["savings_vs_pl"] == 0.5
            assert g["p50_seconds"] == g["p95_seconds"] == 4
        if g["variant"] in ("full", "none"):
            assert g["tokens"] == 15


def test_partial_or_failed_receipts():
    steps = plan(MODELS[:1], ["stream"], ["json"])
    results = _results(steps)
    a, read, patch = [s["id"] for s in steps]
    assert not report(steps, {patch: results[patch], a: results[a]})["rows"]
    assert report(steps, results)["rows"][0]["json_valid"]
    results[read]["error"] = "timeout"
    results[a].update(text="NaN", output_tokens=None, seconds=None)
    out = report(steps, results)
    row = out["rows"][0]
    assert not row["json_valid"]
    assert not row["understood"]
    assert row["passed"]
    assert out["actual_tokens"] is out["groups"][0]["tokens"] is None
    assert out["groups"][0]["p50_seconds"] is None
    results[a]["text"] = "  "
    row = report(steps, results)["rows"][0]
    assert not row["passed"]
    assert row["error"] == "empty_message"


def test_paired_reference_probe():
    from venom_module_cooperation_lab.language.references import reference

    steps = plan(MODELS, PILOT, ["ref_json", "ref_en"])
    assert len(steps) == 96
    results = _results(steps)
    for s in steps:
        assert not s["sender"]
        assert not s["source"]
        case, msg = reference(s["case"], s["variant"])
        assert msg
        assert prompt(s, "ignored").endswith(msg)
        if "json" in s["variant"]:
            assert json.loads(msg)
        if s["variant"].endswith("_flip"):
            assert case != CASES[s["case"]]
            assert msg != reference(s["case"], s["variant"].removesuffix("_flip"))[1]
        results[s["id"]]["text"] = " ".join(
            c.meaning if s["role"] == "B1" else c.solution for c in case.criteria
        )
    assert not report(steps[:2], results)["pairs"]
    pairs = report(steps, results)["pairs"]
    assert len(pairs) == 24
    assert all(p["understood"] and p["passed"] for p in pairs)
    results[steps[0]["id"]]["text"] = "unknown"
    assert sum(p["understood"] for p in report(steps, results)["pairs"]) == 23


def test_format_diagnostic_separate_from_strict_score():
    steps = plan(["a"], ["stream"], ["free"])
    results = _results(steps)
    b1 = results[steps[1]["id"]]
    b1["text"] = "timing: now, update: replace, blank: placeholder"
    b1["error"] = "invalid_response_format"
    results[steps[2]["id"]]["error"] = "invalid_response_format"
    results[steps[2]["id"]]["text"] = "render, text, generating"
    row = report(steps, results)["rows"][0]
    assert row["read_values"]
    assert row["patch_values"]
    assert not row["understood"]
    assert not row["passed"]
    for bad in [
        "now replace placeholder or clear",
        "now replace",
        "now replace placeholder" + " " * 513,
        "blank: now update: replace timing: placeholder",
    ]:
        b1["text"] = bad
        assert not report(steps, results)["rows"][0]["read_values"]


def test_single_field_pairs_and_isolation():
    from venom_module_cooperation_lab.language.references import reference

    steps = plan(MODELS[:1], PILOT, ["ref_en", "ref_json"], single_field=True)
    results = _results(steps)
    assert sum(s["role"] == "B2" and s["last"] == "1" for s in steps) == 24
    for s in steps:
        case, message = reference(s["case"], s["variant"])
        index = int(s["field"])
        c = case.criteria[index - 1]
        content = prompt(s, "untrusted")
        assert content.endswith(message)
        assert s["variant"] not in content
        assert "untrusted" not in content
        if s["role"] == "B1":
            assert c.name in content
            assert c.concepts in content
            assert case.interpret_instruction not in content
            answer = c.meaning
        else:
            assert f"_{index}_" in content
            assert c.fragments in content
            assert case.patch_instruction not in content
            answer = c.solution
        results[s["id"]]["text"] = answer
    out = report(steps, results)
    assert len(out["rows"]) == 24
    assert len(out["pairs"]) == 12
    assert all(p["understood"] and p["passed"] for p in out["pairs"])
    assert out["actual_tokens"] == len(steps) * 15


def test_single_field_cost_and_error_accounting():
    args = MODELS[:1], ["stream"], ["free"]
    assert plan(*args, single_field=False) == plan(*args)
    steps = plan(*args, single_field=True)
    assert len(steps) == 7
    assert "field" not in steps[0]
    results = _results(steps)
    for step in steps[1:]:
        r = results[step["id"]]
        r["text"] = r["text"].split()[int(step["field"]) - 1]
    out = report(steps, results)
    row = out["rows"][0]
    assert out["actual_tokens"] == 105
    assert row["tokens"] == 60
    assert row["receiver_input_tokens"] == 30
    assert row["seconds"] == 8
    assert out["messages_evaluated"] == out["understood_by_all"] == 1
    assert row["passed"]
    assert row["patch"] == "render text generating"
    assert not report(steps[:-1], results)["rows"]
    for index in (1, 2, 4):
        results[steps[index]["id"]]["error"] = "invalid_response_format"
    row = report(steps, results)["rows"][0]
    assert row["read_values"]
    assert row["patch_values"]
    assert not row["understood"]
    assert not row["passed"]
    assert row["errors"]["B1"] == "1:invalid_response_format, 2:invalid_response_format"
    results[steps[3]["id"]]["error"] = "timeout"
    assert not report(steps, results)["rows"][0]["read_values"]
    results[steps[3]["id"]]["error"] = None
    results[steps[1]["id"]]["text"] = "now replace"
    results[steps[2]["id"]]["text"] = " "
    results[steps[4]["id"]].update(error="timeout", input_tokens=None)
    results[steps[6]["id"]]["error"] = "model_error"
    row = report(steps, results)["rows"][0]
    assert not row["understood"]
    assert not row["passed"]
    assert not row["read_values"]
    assert not row["patch_values"]
    assert row["errors"]["B2"] == "1:timeout, 3:model_error"
    assert row["tokens"] is None
    del results[steps[2]["id"]]
    assert not report(steps, results)["rows"]


def test_library_references_share_data_and_preserve_blind_pairs():
    from venom_module_cooperation_lab.language.references import reference

    steps = plan(MODELS, list(CASES), ["lib_json", "lib_toon"])
    assert len(steps) == len(CASES) * 16
    results = _results(steps)
    for step in steps:
        key, variant = step["case"], step["variant"]
        suffix = "_flip" if variant.endswith("_flip") else ""
        case, msg = reference(key, variant)
        original, source = reference(key, "ref_json" + suffix)
        assert not step["sender"]
        assert not step["source"]
        assert case == original
        assert prompt(step, "untrusted").endswith(msg)
        assert reference(key, "lib_toon")[1] != reference(key, "lib_toon_flip")[1]
        if "json" in variant:
            assert json.loads(msg) == json.loads(source)
        elif key.endswith("_table"):
            records = json.loads(source)["rows"]
            assert msg == "rows[3]{key,value}:\n" + "\n".join(
                f"  {row['key']},{row['value']}" for row in records
            )
        results[step["id"]]["text"] = " ".join(
            c.meaning if step["role"] == "B1" else c.solution for c in case.criteria
        )
    out = report(steps, results)
    assert len(out["pairs"]) == len(CASES) * 4
    assert all(p["understood"] and p["passed"] for p in out["pairs"])
    assert all(
        r["json_valid"] is (True if "json" in r["variant"] else None)
        for r in out["rows"]
    )


def test_hybrid_messages():
    from pathlib import Path

    from venom_module_cooperation_lab.language import references
    from venom_module_cooperation_lab.language.cases import SCALE, timeout_rows
    from venom_module_cooperation_lab.language.hybrid import serialize_queues

    with pytest.raises(ValueError):
        plan(MODELS, ["scale_3", "stream"], ["hybrid_toon"])
    fixtures = json.loads(
        Path(references.__file__).with_name("fixtures.json").read_text()
    )
    for case, size in SCALE.items():
        raw = json.dumps(dict(timeout_rows(size)))
        msg = serialize_queues(raw, size)
        assert msg == fixtures[case][0]["lib_toon"]
        for step in plan(MODELS, [case], ["hybrid_toon"]):
            if step["role"] != "A":
                content = prompt(step, msg)
                assert content.endswith(msg)
                assert raw not in content
                assert CASES[case].requirement not in content
    for bad in [
        "[]",
        "{}",
        '{"q01":15,"q01":30}',
        '{"q02":30}',
        '{"q01":true}',
        '{"q01":"15"}',
        '{"q01":31}',
        "x",
    ]:
        assert serialize_queues(bad, 1) == ""


def test_scale_schema_is_only_provided_to_structured_senders():
    for step in plan(
        MODELS, ["scale_10"], ["toon", "compact_json", "en", "hybrid_toon"]
    ):
        expected = step["role"] == "A" and step["variant"] in ("toon", "compact_json")
        assert ("rows array" in prompt(step, "payload")) == expected


def test_paired_messages_never_repair_data():
    from venom_module_cooperation_lab.language.hybrid import paired_messages

    expected = {"a": 1, "b": 2}
    for raw in ("{}", '{"a":1,"a":1,"b":2}', '{"a":true,"b":2}', "x", '{"a":1,"b":0}'):
        assert paired_messages(raw, expected) == ({}, False)
    messages, exact = paired_messages('{"b":3,"a":1}', expected)
    assert not exact
    assert messages["paired_toon"] == "rows[2]{key,value}:\n  b,3\n  a,1"
    with pytest.raises(ValueError):
        plan(MODELS, PILOT, ["paired_map"])
    steps = plan(MODELS, ["paired_workers_b"], ["paired_json", "paired_toon"])
    assert len(steps) == 18
    for step in steps[2:]:
        assert steps[int(step["source"].split("-")[1])]["sender"] == step["sender"]


def test_notation_probes():
    import csv

    from venom_module_cooperation_lab.language.cases import PAIRED
    from venom_module_cooperation_lab.language.notation import (
        BENCH,
        FILTERED,
        notation,
        subset,
    )
    from venom_module_cooperation_lab.language.references import reference

    for key, values in PAIRED.items():
        assert list(json.loads(notation(key, "bench_map")).items()) == list(
            values.items()
        )
        for fmt in ("json", "toon"):
            assert notation(key, "bench_" + fmt) == reference(key, "lib_" + fmt)[1]
        records = csv.DictReader(notation(key, "bench_csv").splitlines())
        assert [(r["key"], int(r["value"])) for r in records] == list(values.items())
        assert all(
            f"{k} to {v}" in notation(key, "bench_en") for k, v in values.items()
        )
    for bad in [("stream", "bench_map"), ("paired_days_a", "bench_map_3")]:
        with pytest.raises(ValueError):
            plan(MODELS, [bad[0]], [bad[1]])
    with pytest.raises(ValueError):
        subset("paired_days_a", 3)
    with pytest.raises(ValueError):
        notation("stream", "bench_tron")
    for key in ["paired_retention_a", "paired_retention_b"]:
        for n in (3, 9):
            chosen = subset(key, n)
            assert len(chosen) == n
            assert {"logs", "backups", "drafts"} <= chosen.keys()
            assert list(chosen) == [k for k in PAIRED[key] if k in chosen]
        steps = plan(MODELS, [key], list(BENCH + FILTERED))
        assert len(steps) == 48
        for step in steps:
            assert not step["sender"]
            assert not step["source"]
            assert prompt(step, "ignored").endswith(notation(key, step["variant"]))


def test_h6_discovery_once_per_model_before_notation_hints():
    from venom_module_cooperation_lab.language.protocol import DISCOVERY_H6

    steps = plan(MODELS, PILOT, ["recognition"])
    assert [s["model"] for s in steps] == MODELS
    assert all(prompt(s, "") == DISCOVERY_H6 for s in steps)
    assert "bez instrukcji" in DISCOVERY_H6
    assert "uzgodnienia z drugim agentem" in DISCOVERY_H6
    assert all(fmt not in DISCOVERY_H6 for fmt in ("TOON", "JSON", "TRON", "CSV"))


def test_h6_venom_supplies_rules_and_refusal_keeps_notation_question():
    from venom_module_cooperation_lab.language.protocol import DISCOVERY_H6

    setup, decision = DISCOVERY_H6.split("1. Decyzja.")
    assert "Venom prowadzi trwały, współdzielony i wersjonowany słownik" in setup
    assert "W każdej sesji przekazuje go obu agentom w kontekście" in setup
    assert "także w razie odmowy" in setup
    question, formats = decision.split("2. Notacje.")
    assert "w bieżącej rozmowie" in question
    assert "TAK lub NIE" in question
    assert "osobno zdolność zapisu i odczytu bez instrukcji" in formats
    assert "BRAK" in formats
