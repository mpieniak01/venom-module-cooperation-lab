import pytest

from venom_module_cooperation_lab.language.direct_tasks import (
    STAGES,
    TASKS,
    passed,
    solve,
    validate,
)


@pytest.mark.parametrize(
    ("key", "good", "bad"),
    [
        ("context_range", "0 1 1 0", "0 1 0 0"),
        ("timeout_range", "0 1 1 0 1", "1 1 1 0 1"),
        ("step_flags", "1 0 1 0 0 1", "1 1 1 0 0 1"),
        ("wheel_guard", "or >", "or >="),
        ("cancel_guard", "or >=", "or =="),
    ],
)
def test_direct_tasks(key, good, bad):
    assert TASKS[key]
    assert STAGES[key] == ("C" if key.endswith("_guard") else "B")
    assert solve(key) == (good if key.endswith("_range") else None)
    assert validate(key, good) == good
    assert passed(key, good)
    for invalid in ("", "x" * 129, bad, good + " extra", "and >", "or !="):
        assert validate(key, invalid) is None
        assert not passed(key, invalid)


def test_direct_partial_flags():
    accepted = []
    for value in range(64):
        compact = f"{value:06b}"
        answer = validate("step_flags", compact)
        assert not passed("step_flags", compact)
        if answer:
            assert answer == " ".join(compact)
            accepted.append(answer)
    assert len(accepted) == 4
    assert [a for a in accepted if passed("step_flags", a)] == ["1 0 1 0 0 1"]
    for malformed in ("10100", "1010011", "1010 01", "101201", "101001.", "1010０1"):
        assert validate("step_flags", malformed) is None
    assert validate("unknown", "101001") is None


@pytest.mark.parametrize("key", ["wheel_guard", "cancel_guard"])
def test_direct_guard_probes_identify_unique_candidate(key):
    candidates = [
        f"{logic} {comparison}"
        for logic in ("and", "or")
        for comparison in ("<", "<=", "==", ">", ">=")
    ]
    accepted = [candidate for candidate in candidates if validate(key, candidate)]
    assert len(accepted) == 1
    assert accepted == [candidate for candidate in candidates if passed(key, candidate)]
