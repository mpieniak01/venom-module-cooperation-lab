"""Offline R22 controls. No host model or network requests."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import run_r22
from venom_module_cooperation_lab.language.blind_cases import cases
from venom_module_cooperation_lab.language.blind_policy import Receipt, Request, verify
from venom_module_cooperation_lab.language.blind_study import collect, score


def receipt(value):
    return Receipt(value, 12, 2, 0.1)


def test_no_key_or_unrequested_source_reaches_model():
    items = tuple(
        replace(
            c,
            expected="SECRET",
            decisive="HIDDEN",
            contract="ONLY_THIS",
            state="UNREQUESTED",
            trace="TRACE_ONLY",
        )
        for c in cases()
    )
    prompts = []

    def answer(prompt):
        prompts.append(prompt)
        return receipt(" Contract " if "Which missing" in prompt else "defer")

    run = collect(items, answer)
    assert len(prompts) == 120
    assert all(c.case_id not in p for c in items for p in prompts)
    assert all("SECRET" not in p and "HIDDEN" not in p for p in prompts)
    assert sum("UNREQUESTED" in p for p in prompts) == 30
    assert sum("TRACE_ONLY" in p for p in prompts) == 60
    assert sum("ONLY_THIS" in p for p in prompts) == 60
    assert [next(iter(row)) for row in list(run.values())[:4]] == [
        "peer",
        "trace",
        "adaptive",
        "all",
    ]
    assert {c.case_id for c in items if c.family == "session"} == set(list(run)[-10:])
    assert all(row["adaptive"].decision == "DEFER" for row in run.values())


def test_invalid_is_never_defer():
    items = cases()
    bad = collect(items, lambda _: receipt("trace or contract"))
    results = score(items, bad)["total"]
    for arm in ("trace", "adaptive", "all"):
        assert results[arm]["invalid"] == results[arm]["calls"] == 30
        assert results[arm]["correct_defer"] == 0
        assert results[arm]["error_per_approval"] is None
        assert results[arm]["tokens_per_correct"] is None
    with pytest.raises(ValueError, match="unknown arm"):
        verify("other", Request("", "", ""), Mock(), Mock())


def test_refuse_partial_run_and_duplicates():
    items = cases()
    with pytest.raises(ValueError, match="unique"):
        collect(items[:-1] + (items[0],), Mock())
    run = collect(items, lambda _: receipt("DEFER"))
    del run[items[0].case_id]["peer"]
    with pytest.raises(ValueError, match="incomplete"):
        score(items, run)


def test_paired_counts_include_unsupported_approvals_and_cost():
    items = cases()
    run = collect(
        items, lambda p: receipt("state" if "Which missing" in p else "ACCEPT")
    )
    for row in run.values():
        row["adaptive"] = replace(row["adaptive"], decision="REJECT")
    total = score(items, run)["total"]
    fixed = total["trace"]
    adaptive = total["adaptive"]
    assert fixed["false_approvals"] == sum(c.expected != "ACCEPT" for c in items)
    assert fixed["approvals"] == 30
    assert adaptive["tokens"] == 840
    assert adaptive["p95_s"] == pytest.approx(0.2)
    assert adaptive["correct"] == sum(c.expected == "REJECT" for c in items)
    assert total["paired"] == {
        "avoided": fixed["false_approvals"],
        "added": 0,
        "gains": adaptive["correct"],
        "losses": fixed["correct"],
    }
    assert total["peer"]["p95_s"] is None


def test_offline_lock_and_cleanup(monkeypatch):
    host = Mock()
    host.claim_offline_host.return_value = False
    with pytest.raises(RuntimeError, match="exclusive"):
        run_r22.experiment(host, "test")
    host.acquire.assert_not_called()
    host.claim_offline_host.return_value = True
    monkeypatch.setattr(run_r22, "backend_model_idle", lambda _: True)
    adapter = Mock()
    adapter.load.return_value = {"quantization": "Q4_K_M"}
    monkeypatch.setattr(run_r22, "OllamaAdapter", lambda *_: adapter)
    adapter.generate.return_value = SimpleNamespace(
        stop_reason="stop",
        quiescent=True,
        input_tokens=None,
        output_tokens=2,
        generation_s=0.1,
        text="DEFER",
    )
    with pytest.raises(RuntimeError, match="incomplete"):
        run_r22.experiment(host, "test")
    adapter.close.assert_called_once()
    host.acquire.return_value.release.assert_called_once()
    adapter.generate.return_value.input_tokens = 15
    report = run_r22.experiment(host, "test")
    assert report["summary"]["total"]["trace"]["tokens"] == 510
    assert len(report["observations"]) == 30


def test_report_is_private_and_never_replaces_existing_file(tmp_path):
    path = tmp_path / "r22-run.json"
    run_r22.save_report(path, {"summary": {"total": 30}})
    assert path.stat().st_mode & 0o777 == 0o600
    assert json.loads(path.read_text()) == {"summary": {"total": 30}}
    with pytest.raises(FileExistsError):
        run_r22.save_report(path, {"summary": {"total": 0}})
    assert json.loads(path.read_text()) == {"summary": {"total": 30}}
    assert list(tmp_path.iterdir()) == [path]


def test_report_is_not_published_if_serialization_fails(tmp_path):
    path = tmp_path / "r22-run.json"
    with pytest.raises(ValueError):
        run_r22.save_report(path, {"bad": float("nan")})
    assert list(tmp_path.iterdir()) == []
