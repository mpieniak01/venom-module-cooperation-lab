import subprocess
import sys
from pathlib import Path

import pytest

from venom_module_cooperation_lab.language import r14_replay
from venom_module_cooperation_lab.language.coding_tasks import (
    TASKS,
    baseline,
    passed,
    validate,
)


@pytest.mark.parametrize(
    ("key", "answer", "heuristic"),
    [
        ("eval_defaults", "30 2048 1", "30 2048 1"),
        ("eval_bounds", "128 16384 300", "128 16384 300"),
        ("poll_clamp", "max min", "max min"),
        ("stream_stop", "and >=", "and =="),
    ],
)
def test_coding_tasks(key, answer, heuristic):
    assert key in TASKS
    assert baseline(key) == heuristic
    assert validate(key, answer) == answer
    assert passed(key, answer)
    wrapped = "`" + answer.replace(" ", ", ") + "`"
    assert validate(key, wrapped) == answer
    assert not passed(key, wrapped)
    for invalid in ("", "a " * 80, answer + " extra", answer + ",", "x y", "1 2 3"):
        assert validate(key, invalid) is None
        assert not passed(key, invalid)


def test_hidden_cases_do_not_leak():
    assert validate("stream_stop", "and ==") == "and =="
    assert not passed("stream_stop", "and ==")
    assert validate("poll_clamp", "min max") is None
    assert not passed("poll_clamp", "min max")


def test_coding_r14_observed_failures():
    # A reordered tuple and a missing field are not formatting defects.
    for text in ("1 30 2048", "30 2048 "):
        assert validate("eval_defaults", text) is None
        assert not passed("eval_defaults", text)
    assert validate("stream_stop", "and ==") is not None
    assert not passed("stream_stop", "and ==")
    assert passed("stream_stop", "and >=")


def test_stream_stop_replay_offline():
    root = Path(__file__).resolve().parents[1]
    expected = (root / "docs/R14_REPLAY.md").read_text(encoding="utf-8")
    transcript = expected.split("```text\n")[1].split("```")[0]
    assert r14_replay.replay() + "\n" == transcript
    cli = subprocess.run(
        [sys.executable, "-S", "-m", r14_replay.__name__],
        cwd=root,
        text=True,
        capture_output=True,
        check=True,
        timeout=10,
    )
    assert cli.stdout == transcript


def test_replay_rejects_changed_record(monkeypatch):
    monkeypatch.setattr(r14_replay, "RECORDED_GEMMA", "and >=")
    with pytest.raises(ValueError, match="agreement"):
        r14_replay.replay()


def test_replay_needs_alternatives(monkeypatch):
    monkeypatch.setattr(r14_replay, "CANDIDATES", ("and ==",))
    with pytest.raises(ValueError, match="ambiguity"):
        r14_replay.replay()


@pytest.mark.parametrize(
    ("delta", "error"),
    [(1, "counterexample"), (-1, "unique replacement after")],
)
def test_replay_detects_ignored_observation(monkeypatch, delta, error):
    original = r14_replay.remaining

    def ignore_one(candidates, probes):
        if probes[0][1] == delta:
            return candidates
        return original(candidates, probes)

    monkeypatch.setattr(r14_replay, "remaining", ignore_one)
    with pytest.raises(ValueError, match=error):
        r14_replay.replay()


def test_replay_detects_changed_final_grade(monkeypatch):
    monkeypatch.setattr(r14_replay.coding_tasks, "passed", lambda *_: True)
    with pytest.raises(ValueError, match="grade"):
        r14_replay.replay()
