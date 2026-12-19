import pytest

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
