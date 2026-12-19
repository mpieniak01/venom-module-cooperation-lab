import pytest

from venom_module_cooperation_lab.language import search_channel as channel
from venom_module_cooperation_lab.language import search_tasks as tasks


@pytest.mark.parametrize(
    ("key", "answer", "method"),
    [
        ("utf8", "1 2 4", "direct"),
        ("better", "or <", "unique"),
        ("suite", "or >", "adaptive"),
        ("expired", "and >=", "adaptive"),
        ("prefix", "and >", "local"),
    ],
)
def test_search_candidates(key, answer, method):
    assert tasks.trace(key)["method"] == method
    assert tasks.solve(key) == (None if method == "local" else answer)
    assert tasks.validate(key, " " + answer) == answer
    assert tasks.validate(key, "x" * 129) is None
    assert tasks.validate(key, "bad") is None
    assert tasks.passed(key, answer)
    assert not tasks.passed(key, "bad")
    if key != "utf8":
        assert [c for c in tasks.CANDIDATES if tasks.passed(key, c)] == [answer]


def test_search_disagreement(monkeypatch):
    example = tasks.EXAMPLES["suite"]
    before, probe, left = tasks.narrow(example)
    assert (
        before == ("or >", "or >=") and probe == (False, 0, False) and left == ("or >",)
    )
    assert tasks.narrow(tasks.Examples(example.initial, ((False, 0, True),)))[2] == (
        "or >=",
    )
    assert tasks.narrow(tasks.Examples(example.initial, example.initial))[1] is None
    with pytest.raises(ValueError, match="inconsistent"):
        tasks.narrow(tasks.Examples(((True, 1, True), (True, 1, False)), ()))
    monkeypatch.setattr(
        tasks, "passed", lambda *_: pytest.fail("hidden grade during planning")
    )
    assert [s["task"] for s in channel.schedule("local", 17)] == ["prefix"]
    assert channel.freeze("local", 17)["stop"]["max_calls"] == 1


def test_search_prefix_offline_with_reachable_equality():
    # Sensitivity only. A matching prefix cannot be shorter than the output.
    _, _, left = tasks.narrow(tasks.EXAMPLES["prefix"])
    assert len(left) == 5
    output = [7, 8]
    candidate = output.copy()
    equality = (candidate[: len(output)] == output, len(candidate) - len(output), False)
    assert equality in tasks.EXAMPLES["prefix"].pool
    assert tasks.remaining(left, (equality,)) == ("and >",)
    assert tasks.passed("prefix", "and >")
    assert tasks.solve("prefix") is None
