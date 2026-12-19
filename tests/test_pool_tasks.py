import json

import pytest

from venom_module_cooperation_lab.language import pool_tasks as tasks


@pytest.mark.parametrize(
    ("key", "answer", "base", "empty", "checked", "expansion"),
    [
        ("board_size", "or !=", None, "or !=", "or !=", "empty"),
        ("row_count", "or !=", "or <", "or <", "or !=", "singleton"),
        ("page_limit", "or <", "or <", "or <", "or <", "singleton"),
        ("model_name", "or >", None, None, None, None),
        ("judge_score", "and <", None, None, None, None),
    ],
)
def test_pool_policies(key, answer, base, empty, checked, expansion):
    policies = ("base", "empty", "checked")
    assert [tasks.solve(key, p) for p in policies] == [base, empty, checked]
    traces = [json.loads(json.dumps(tasks.trace(key, p))) for p in policies]
    assert all(t["seed"] == traces[0]["seed"] for t in traces)
    assert all(t["probes"] == traces[-1]["probes"][: len(t["probes"])] for t in traces)
    assert traces[-1]["expansion"] == expansion
    assert traces[-1]["expanded"] == (expansion is not None)
    assert len(traces[-1]["probes"]) <= 2
    assert tasks.validate(key, " " + answer + "\n") == answer
    assert [c for c in tasks.FULL if tasks.passed(key, c)] == [answer]
    assert all(
        tasks._matches(answer, (tasks._observe(key, *row),)) for row in tasks._INPUTS
    )


def test_pool_limits_and_partial_checks():
    with pytest.raises(ValueError, match="invalid_pool_policy"):
        tasks.solve("model_name", "invalid")
    for bad in ("", "or", "and ==", "or > # explanation", "or >" + " " * 128):
        assert tasks.validate("model_name", bad) is None
    assert tasks.validate("row_count", "or <") is None
    assert tasks.validate("model_name", "or <") == "or <"
    assert not tasks.passed("model_name", "or <")


def test_pool_last_probe_singleton_must_be_checked(monkeypatch):
    monkeypatch.setitem(
        tasks._SEEDS, "judge_score", ((False, -1), (False, 0), (True, -1))
    )
    assert tasks.solve("judge_score", "base") == "and <"
    result = tasks.trace("judge_score")
    assert len(result["probes"]) == 2
    assert result["expanded"]
    assert tasks.solve("judge_score") is None


def test_pool_no_informative_probe(monkeypatch):
    monkeypatch.setattr(tasks, "_INPUTS", ((True, 1),))
    assert tasks.trace("model_name")["probes"] == []


def test_boundary_probe_limits_and_outside_pool():
    from itertools import product

    from venom_module_cooperation_lab.language import boundary_audit as audit

    # All Boolean functions over the six abstract inputs, including 52
    # functions outside the supported language. Check the entire domain.
    accepted = 0
    for bits in product((False, True), repeat=6):
        expected = dict(zip(audit.INPUTS, bits, strict=True))

        def observe(f, d, expected=expected):
            return f, d, expected[f, d]

        for options in (tasks.FULL, tuple(reversed(tasks.FULL))):
            run = audit.replay((), observe, True, 6, options)
            assert len({tuple(p[:2]) for p in run["probes"]}) == len(run["probes"])
            if run["answer"] and all(
                tasks._matches(run["answer"], (observe(*p),)) for p in audit.INPUTS
            ):
                accepted += 1
    assert accepted == 24
    assert (
        audit.replay(
            ((False, 0, False), (False, 0, True)), observe, True, 1, tasks.FULL
        )["remaining"]
        == 0
    )
