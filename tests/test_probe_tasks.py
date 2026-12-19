import json

import pytest

from venom_module_cooperation_lab.language import probe_tasks as tasks


@pytest.mark.parametrize(
    ("key", "answer", "sizes", "methods", "extra"),
    [
        ("memory_pair", "and ==", (1, 1, 1), ("unique", "unique"), 0),
        ("cache_ttl", "and <", (2, 1, 1), ("adaptive", "adaptive"), 1),
        ("message_size", "or >", (4, 2, 1), ("ambiguous", "adaptive"), 2),
        ("context_size", "or >", (7, 4, 2), ("ambiguous", "ambiguous"), 2),
        ("token_length", "or !=", (0, 0, 0), ("missing", "missing"), 0),
    ],
)
def test_probe_limits(key, answer, sizes, methods, extra):
    first = json.loads(json.dumps(tasks.trace(key)))
    second = json.loads(json.dumps(tasks.trace(key, 2)))
    assert (first["initial"], first["remaining"], second["remaining"]) == sizes
    assert (first["method"], second["method"]) == methods
    assert first["seed"] == second["seed"]
    assert first["probes"] == second["probes"][:1]
    assert len(second["probes"]) == extra
    assert set(second["candidates"]) <= set(first["candidates"])
    assert [tasks.solve(key, i) for i in (1, 2)] == [
        answer if n == 1 else None for n in sizes[1:]
    ]
    for limit in (1, 2):
        assert tasks.validate(key, " " + answer + "\n", limit) == answer
    assert [
        a for a in (*tasks.CANDIDATES, "and !=", "or !=") if tasks.passed(key, a)
    ] == [answer]
    assert all(
        tasks._observe(key, f, d)[2] == (tasks._matches(answer, ((f, d, True),)))
        for f, d in tasks._INPUTS
    )


def test_probe_validation_is_partial():
    assert tasks.validate("context_size", "or <", 2) == "or <"
    assert not tasks.passed("context_size", "or <")
    assert tasks.validate("token_length", "or ==") is None
    assert tasks.validate("token_length", "and !=") is None
    assert tasks.validate("message_size", "or !=") == "or !="
    assert tasks.validate("message_size", "or !=", 2) is None
    for bad in ("", "or", "or > # explanation", "or >" + " " * 128):
        assert tasks.validate("message_size", bad) is None


def test_probe_no_informative_input(monkeypatch):
    monkeypatch.setattr(tasks, "_INPUTS", ((True, 1),))
    assert tasks.trace("context_size", 2)["probes"] == []
    assert tasks.solve("context_size", 2) is None
    for limit in (0, 3, True):
        with pytest.raises(ValueError, match="invalid_probe_limit"):
            tasks.trace("context_size", limit)
