"""No model, host network, transcript or real operator archive."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import Request

from venom_module_cooperation_lab.errors import LabError
from venom_module_cooperation_lab.language import (
    campaign,
    channel,
    path_budget,
    remote_api,
)
from venom_module_cooperation_lab.language import (
    comparison_remote as remote,
)
from venom_module_cooperation_lab.language.service import fingerprint

MODEL = "fixture/remote"


def _matrix(goal):
    return campaign.target(campaign.Campaign(goal=goal, model="fixture", budget=50))


def _answer(step):
    key = json.loads(step["key"])
    if "accepted" in key:
        return key["accepted"][0]
    key["return"] = key["route"][::-1]
    return json.dumps(key)


@pytest.mark.parametrize("goal", ["channel", "laws"])
async def test_remote_resumes_without_repeating_dispatch(goal, rig, monkeypatch):
    store = rig[0].store
    matrix = _matrix(goal)
    rows = remote._sample(matrix)
    assert len(rows) == 4
    assert {s["variant"] for s in rows} == (
        {"en", "json"} if goal == "channel" else {"blind", "full"}
    )
    local = {
        s["id"]: dict(
            text=_answer(s),
            prompt_sha256=fingerprint(channel.render(s, "")),
            input_tokens=3,
            output_tokens=2,
        )
        for s in rows
    }
    request = Mock(
        spec=Request,
        app=SimpleNamespace(state=SimpleNamespace()),
    )
    stop = asyncio.Event()
    request.is_disconnected.return_value = False
    sent: list[str] = []

    async def dispatch(**kwargs):
        assert kwargs["user"] == channel.render(rows[len(sent)], "")
        sent.append(kwargs["user"])
        if len(sent) == 1:
            stop.set()
        return dict(
            model=MODEL,
            confirmed_model=MODEL,
            provider="mock",
            confirmed_provider="mock",
            receipt_id=kwargs["request_id"],
            text="unexpected" if len(sent) == 1 else _answer(rows[len(sent) - 1]),
            cost_usd="0.001",
            usage=dict(prompt_tokens=5, completion_tokens=2),
            finish_reason="stop",
        )

    host = SimpleNamespace(
        quote_isolated=lambda **kw: dict(
            provider="mock", quote_hash="quote", estimated_usd="0.002"
        ),
        execute_isolated=dispatch,
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    assert remote.needs_route(store, matrix, MODEL)
    assert remote.plan(store, matrix, MODEL, 3, "0.1")["reason"] == "calls"
    assert remote.plan(store, matrix, MODEL, 4, "0.001")["reason"] == "usd"
    quote = remote.plan(store, matrix, MODEL, 4, "0.01")
    assert quote["calls"] == 4
    assert quote["maximum_usd"] == "0.008"

    async def execute(plan):
        await remote.execute(request, store, matrix, MODEL, plan, plan["digest"], stop)

    with pytest.raises(LabError, match="campaign_stopped"):
        await execute(quote)
    stop.clear()
    with pytest.raises(LabError, match="language_plan_changed"):
        await execute(quote)
    with pytest.raises(LabError, match="language_evidence_incomplete"):
        remote.metrics(store, matrix, MODEL, local)
    remaining = remote.plan(store, matrix, MODEL, 3, "0.01")
    assert remaining["calls"] == 3
    assert remaining["reused"] == 1
    assert remaining["reused_cost"] == "0.001"
    await execute(remaining)
    assert len(set(sent)) == len(sent) == 4
    assert path_budget.summary(store, "openrouter", MODEL)["calls"] == 4
    assert not remote.needs_route(store, matrix, MODEL)
    monkeypatch.setattr(remote_api, "_host", lambda: None)
    assert remote.plan(store, matrix, MODEL, 0, "0")["reason"] == "complete"
    result = remote.metrics(store, matrix, MODEL, local)
    assert result["total"] == result["local_passed"] == 4
    assert result["remote_passed"] == 3
    assert result["cost"] == "0.004"
    assert result["remote_tokens"] == 28
    assert result["local_tokens"] == 20
    first = local[rows[0]["id"]]
    first["input_tokens"] = None
    assert remote.metrics(store, matrix, MODEL, local)["local_tokens"] is None
    first["prompt_sha256"] = "changed"
    with pytest.raises(LabError, match="language_plan_changed"):
        remote.metrics(store, matrix, MODEL, local)
    store._connection().execute(
        "UPDATE language_r9 SET evidence=json_set(evidence,'$.receipt.text','changed')"
    )
    with pytest.raises(LabError, match="language_plan_changed"):
        remote.needs_route(store, matrix, MODEL)


async def test_remote_rejects_transcripts_and_reserved_budget(rig, monkeypatch):
    store = rig[0].store
    matrix = _matrix("turing")
    with pytest.raises(LabError, match="invalid_path_step"):
        remote.plan(store, matrix, MODEL, 4, "0.1")
    path_budget.reserve(store, "openrouter", MODEL, "B", "previous", 30, "0.01")
    host = SimpleNamespace(
        quote_isolated=lambda **kw: dict(
            provider="mock", quote_hash="quote", estimated_usd="0.002"
        )
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    plan = remote.plan(store, _matrix("channel"), MODEL, 4, "0.1")
    assert plan["reason"] == "route_or_limit"
    assert not plan["offers"]


def test_reject_incomplete_sample(monkeypatch):
    matrix = _matrix("channel")
    monkeypatch.setattr(type(matrix), "steps", lambda self: [])
    with pytest.raises(LabError, match="language_plan_changed"):
        remote._sample(matrix)
