import pytest

from venom_module_cooperation_lab.language.routing_tasks import (
    STAGES,
    TASKS,
    passed,
    solve,
    validate,
)


@pytest.mark.parametrize(
    ("key", "good", "bad"),
    [
        ("turn_fields", "8 1 9", "1 8 9"),
        ("reflection_fields", "32 256 128", "128 32 256"),
        ("message_limit", "1 0 1 0", "0 0 0 0"),
        ("deadline", "ERR 1 120 120", "0 1 120 120"),
        ("solver_limit", "and >=", "and =="),
    ],
)
def test_routing_tasks(key, good, bad):
    assert solve(key) == (good if key.endswith("_fields") else None)
    assert STAGES[key] == ("C" if key == "solver_limit" else "B")
    assert validate(key, good) == good
    assert passed(key, good)
    formatted = good.replace(" ", ", ")
    assert validate(key, formatted) == good
    assert not passed(key, formatted)
    for invalid in ("", bad, "x" * 129, good + " extra", "or >=", "and >"):
        assert validate(key, invalid) is None
        assert not passed(key, invalid)


def test_routing_parser_uses_structure(monkeypatch):
    header, fields = TASKS["turn_fields"].split("\n", 1)
    monkeypatch.setitem(
        TASKS, "new", header + "\n" + fields.replace("default=8", "default=6")
    )
    assert solve("new") == "6 1 9"
    for malformed in (
        header,
        header + "\n" + fields + "\n" + fields,
        header.split("max_turns")[0] + "\n" + fields,
    ):
        monkeypatch.setitem(TASKS, "new", malformed)
        assert solve("new") is None


def test_routing_offline_compact_flags():
    from venom_module_cooperation_lab.language.routing_tasks import replay_compact_flags

    assert validate("message_limit", "1010") is None
    for number in range(16):
        text = f"{number:04b}"
        answer = replay_compact_flags(text)
        if text == "1010":
            assert answer
            assert passed("message_limit", answer)
        else:
            assert answer is None
    for text in ("101", "01010", "1012", "1010 extra", "1010\n"):
        assert replay_compact_flags(text) is None
