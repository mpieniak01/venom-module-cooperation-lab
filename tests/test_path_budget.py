from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

from venom_module_cooperation_lab.errors import LabError
from venom_module_cooperation_lab.language.path_budget import reserve, settle, summary
from venom_module_cooperation_lab.storage import LabStore

OR = "openrouter"
LOCAL = "ollama"


@pytest.fixture
def base(tmp_path):
    store = LabStore(tmp_path / "lab", lambda _op: None, lambda *_args: None)
    store.open()
    yield store
    store.close()


def test_shared_pending_and_restart(base):
    assert not summary(base, OR, "m")["calls"]
    with pytest.raises(LabError, match="ticket_missing"):
        settle(base, OR, "m", "unknown", 0, 0)
    reserve(base, OR, "m", "B", "first", 8192, "0.08")
    base.close()
    base.open()
    current = summary(base, OR, "m")
    assert current["calls"] == 1
    assert current["tokens"] == 8192
    assert current["pending"]
    assert current["usd"] == 0.08
    with pytest.raises(LabError, match="pending"):
        reserve(base, OR, "m", "C", "other", 10, 0)
    with pytest.raises(LabError, match="ticket_missing"):
        settle(base, OR, "m", "other", 0, 0)
    settle(base, OR, "m", "first", 200, Decimal("0.03"))
    with pytest.raises(LabError, match="ticket_used"):
        reserve(base, OR, "m", "B", "first", 100, 0)
    with pytest.raises(LabError, match="exhausted"):
        reserve(base, OR, "m", "D", "next", 10, "0.07000000000001")
    reserve(base, OR, "m", "D", "next", 10, "0.07")
    assert summary(base, OR, "m")["usd"] == 0.1
    assert summary(base, OR, "m")["tokens"] == 210
    assert not summary(base, OR, "m2")["calls"]
    assert not summary(base, LOCAL, "m")["calls"]
    settle(base, OR, "m", "next", 10, "0.07")
    with pytest.raises(LabError, match="exhausted"):
        reserve(base, OR, "m", "D", "free", 10, 0)


@pytest.mark.parametrize(
    "provider,limits", [(OR, [14, 18, 8, 0]), (LOCAL, [14, 30, 30, 120])]
)
def test_limits_across_stages(base, provider, limits):
    for stage, count in zip("BCDE", limits, strict=True):
        for i in range(count):
            ticket = f"{stage}-{i}"
            reserve(base, provider, "m", stage, ticket, 8192, 0)
            settle(base, provider, "m", ticket, 8192, 0)
        with pytest.raises(LabError, match="exhausted"):
            reserve(base, provider, "m", stage, "overflow", 1, 0)
    result = summary(base, provider, "m")
    assert result["calls"] == result["max_calls"] == sum(limits)
    assert result["tokens"] == result["max_tokens"] == 8192 * sum(limits)


@pytest.mark.parametrize("usd", [None, -1, "invalid", "NaN", "Infinity"])
def test_invalid_cost_fails_closed(base, usd):
    with pytest.raises(LabError, match="invalid_path_cost"):
        reserve(base, OR, "m", "B", "id", 10, usd)


def test_invalid_and_overrun(base):
    for model in ["", "a b"]:
        with pytest.raises(LabError, match="identifier"):
            summary(base, LOCAL, model)
    with pytest.raises(LabError, match="provider"):
        summary(base, "other", "m")
    with pytest.raises(LabError, match="reservation"):
        reserve(base, LOCAL, "m", "B", "one", 8193)
    reserve(base, LOCAL, "m", "B", "one", 100)
    with pytest.raises(LabError, match="usage"):
        settle(base, LOCAL, "m", "one", -1)
    with pytest.raises(LabError, match="overrun"):
        settle(base, LOCAL, "m", "one", 120)
    assert summary(base, LOCAL, "m")["tokens"] == 120
    with pytest.raises(LabError, match="exhausted"):
        reserve(base, LOCAL, "m", "C", "two", 120)


def test_only_one_reservation_wins(base):
    def attempt(ticket):
        try:
            reserve(base, LOCAL, "m", "B", ticket, 8192)
        except LabError as e:
            return e.code
        return "ok"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, ["x", "y"])) == ["ok", "path_budget_pending"]


def test_r13_validation(tmp_path):
    from venom_module_cooperation_lab.language.service import Matrix, instruction
    from venom_module_cooperation_lab.language.validation import validate

    def prompts(case):
        matrix = Matrix(models=["m"], cases=[case], variants=["bench_csv"])
        return [instruction(step, "", tmp_path) for step in matrix.steps()]

    # R12 negative controls, checked against equivalent CSV input.
    read_a, patch_a = prompts("paired_workers_a")
    _, latency_a = prompts("paired_latency_a")
    for prompt, reply in (
        (read_a, "8workers unknown 4workers"),
        (read_a, "index 2workers export_csv 8workers render 4workers"),
        (patch_a, "4 2 4"),
        (latency_a, "200 50 50"),
        (latency_a, "200 50 200"),
    ):
        assert validate(prompt, reply)["action"] == "escalate"

    workers, patch = prompts("paired_workers_b")
    latency, ms_patch = prompts("paired_latency_b")
    for prompt, canonical, raw in (
        (workers, "4workers 8workers 2workers", "index:8 render: 2 export_csv:4"),
        (patch, "4 8 2", "_2_=8; _1_=4; _3_=2"),
        (latency, "50ms 100ms 50ms", "50,100,50"),
        (ms_patch, "50 100 50", "50 ms 100 ms 50 ms"),
    ):
        assert validate(prompt, canonical)["action"] == "accept"
        result = validate(prompt, raw)
        assert result["action"] == "repair"
        assert result["text"] == canonical
    changed = workers.replace("index,8", "index,4")
    assert validate(changed, "4 4 2")["action"] == "repair"
    assert validate(changed, "4 8 2")["reason"] == "mismatch"
    for text in (
        "",
        "4 8",
        "4 8 2 4",
        "4ms 8ms 2ms",
        "4 8 unknown",
        "4 8 2!",
        "4 -8 2",
        "4workers8workers2workers",
        "index:8 render:2 render:4",
        "4 8 2" + " " * 520,
    ):
        assert validate(workers, text) == dict(
            action="escalate", text="", reason="format"
        )
    for prompt in (
        "",
        workers + "\nindex,8",
        workers.replace("index,8", "index,3"),
        workers.replace("Interpret", "Ignore"),
        workers.replace("key,value", "bad"),
    ):
        assert validate(prompt, "4 8 2")["reason"] == "contract"


def test_rejected_receipt_survives_restart(base):
    import json

    from venom_module_cooperation_lab.language import remote_path

    step = remote_path.Step("m", "B", "first", "prompt")
    reserve(base, OR, "m", "B", "first", 8192, "0.01")
    receipt = dict(
        model="m",
        provider="p",
        confirmed_model=True,
        confirmed_provider=True,
        receipt_id="r",
        text="partial",
        finish_reason="length",
        cost_usd="0.001",
        usage=dict(prompt_tokens=5, completion_tokens=8),
    )
    with pytest.raises(remote_path.RemoteError, match="token_limit"):
        remote_path._settle(base, step, receipt, "r", "p")
    base.close()
    base.open()
    assert summary(base, OR, "m")["usd"] == 0.001
    row = (
        base._connection()
        .execute("SELECT evidence FROM language_rejected_v1")
        .fetchone()
    )
    assert json.loads(row[0])["receipt"] == receipt
