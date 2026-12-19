"""Loopback W1 API and an offline host/wheel integration using fake SSE."""

import asyncio
import hashlib
import json
import os
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from venom_core.config import SETTINGS

from venom_module_cooperation_lab.api.routes import router
from venom_module_cooperation_lab.language import remote_api
from venom_module_cooperation_lab.language.manifest import manifest
from venom_module_cooperation_lab.language.references import reference

MODELS = ["vendor/first", "vendor/second"]
PLAN = {"models": MODELS}
RUN = "runs/compare"


@pytest.fixture
async def client(rig, monkeypatch):
    monkeypatch.setattr(SETTINGS, "FEATURE_COOPERATION_LAB", True)
    app = FastAPI()
    app.include_router(router)
    app.state.cooperation_lab_runner = rig[0]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 4400)),
        base_url="http://localhost:8800/api/v1/cooperation-lab/language/openrouter/",
    ) as api:
        yield api


def approval(plan):
    return dict(
        **PLAN,
        approved_hash=plan["plan_hash"],
        stage="pilot",
        max_usd="1",
        max_requests=2,
    )


async def test_controls(client, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()

    def quote(**kwargs):
        return dict(
            provider="mock",
            estimated_usd="0.001",
            quote_hash=hashlib.sha256(kwargs["user"].encode()).hexdigest(),
        )

    async def execute(**kwargs):
        started.set()
        await release.wait()
        return dict(
            receipt_id=kwargs["request_id"],
            cost_usd="0.001",
            text="8 2 4",
            usage=dict(prompt_tokens=10, completion_tokens=5),
            model=kwargs["model"],
            provider="mock",
        )

    from contextlib import asynccontextmanager

    active = []

    @asynccontextmanager
    async def temporary_routes(models):
        active.extend(models)
        try:
            yield
        finally:
            active.clear()

    host = SimpleNamespace(
        quote_isolated=quote,
        execute_isolated=execute,
        temporary_routes=temporary_routes,
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    bad = await client.post("plans", json=PLAN, headers={"origin": "https://x.test"})
    assert bad.status_code == 403
    assert (await client.get(RUN)).status_code == 404
    assert (await client.post(RUN, json=PLAN)).status_code == 422
    body = approval((await client.post("plans", json=PLAN)).json())
    wrong = {**body, "approved_hash": "0" * 64}
    assert (await client.post(RUN, json=wrong)).status_code == 409
    body.update(temporary=True, stage="series", max_requests=192)
    task = asyncio.create_task(client.post(RUN, json=body))
    try:
        await asyncio.wait_for(started.wait(), 5)
        assert active == MODELS
        assert (await client.post(RUN, json=body)).status_code == 409
        assert (await client.post(RUN + "/stop")).status_code == 202
    finally:
        release.set()
        # Drain the request even on assertion failure, preserving the original error.
        await asyncio.gather(asyncio.wait_for(task, 5), return_exceptions=True)
    response = task.result()
    assert not active
    assert response.json()["status"] == "stopped"
    assert (await client.post(RUN + "/stop")).status_code == 404
    assert (await client.get(RUN)).json()["requests"] == 1
    assert "8 2 4" not in response.text
    path = "../trials/openrouter/compare"
    monkeypatch.setattr(remote_api, "_host", lambda: pytest.fail("unexpected provider"))
    archive = await client.get(path)
    assert archive.status_code == 200, archive.text[:150]
    (trial,) = archive.json()
    assert trial["response"]["text"] == "8 2 4"
    assert trial["instruction"]
    assert trial["provider"] == "mock"
    from venom_module_cooperation_lab.language.replay import replay

    assert replay([trial])["differences"] == 0
    assert replay([trial])["outcome"]["criterion_met"] is None
    graded = await client.post(path + "/" + trial["trial_id"] + "/regrade")
    assert graded.status_code == 201
    assert graded.json()["score"] == trial["original"]
    assert (await client.get(path)).json() == [{**trial, "reviews": [graded.json()]}]
    assert (await client.get(path + "-absent")).status_code == 404
    assert (await client.get(RUN)).json()["requests"] == 1


@pytest.mark.parametrize(
    "reason", ["stop", "length", "temporary", "temporary_length", "temporary_429"]
)
async def test_shared_wheel_matrix(client, rig, monkeypatch, tmp_path, reason):
    answers = {}
    for entry in manifest():
        case, _ = reference(entry["case"], entry["variant"])
        answers[entry["user"]] = " ".join(
            c.solution if entry["role"] == "B2" else c.meaning for c in case.criteria
        )
    from venom_core.services import openrouter_chat as capability

    if not callable(getattr(capability, "quote_isolated", None)):
        pytest.skip("Optional isolated OpenRouter unavailable on baseline host")
    core = pytest.importorskip("agent_execution_core")
    from venom_core.services import openrouter_chat as chat
    from venom_core.services import openrouter_runtime as rt
    from venom_core.services import runtime_switch_gate, vast_chat_runtime

    async def offline():
        return None

    monkeypatch.setattr(vast_chat_runtime, "preflight", offline)
    monkeypatch.setattr(
        runtime_switch_gate, "get_runtime_admission", lambda: rig[0].admission
    )
    monkeypatch.setattr(rt, "_STATE", tmp_path / "host")
    monkeypatch.setattr(rt, "credential", lambda: "only-a-fixture")
    monkeypatch.setattr(rt, "is_enabled", lambda: True)
    monkeypatch.setattr(rt, "cloud_allowed", lambda: True)
    for name in ("MESSAGE", "CONVERSATION", "DAILY"):
        monkeypatch.setattr(SETTINGS, f"OPENROUTER_{name}_LIMIT_USD", "2")
    catalog = [
        rt._catalog_row(
            dict(
                id=model,
                provider_endpoint="fixture",
                context_length=8192,
                max_output_tokens=1024,
                pricing=dict(prompt="0.000001", completion="0.000002", request="0"),
            ),
            "fixture",
            core,
        )
        for model in MODELS
    ]
    monkeypatch.setattr(rt, "configured_catalog", lambda: ("fixture", catalog))
    temporary = reason.startswith("temporary")
    from venom_core.services import openrouter_model_catalog as registry

    rate = "0.000001"
    if temporary:

        async def metadata(path, params=None):
            if path == "/models":
                return [
                    {
                        "id": m,
                        "architecture": {
                            "input_modalities": ["text"],
                            "output_modalities": ["text"],
                        },
                    }
                    for m in MODELS
                ]
            return {
                "endpoints": [
                    dict(
                        tag="venice/fp8",
                        provider_name="Venice",
                        status=0,
                        context_length=8192,
                        supported_parameters=["temperature", "max_tokens"],
                        pricing=dict(prompt=rate, completion="0.000002", discount=0.5),
                    )
                ]
            }

        monkeypatch.setattr(registry, "_get", metadata)
        monkeypatch.setattr(registry, "_CACHE", {})
        monkeypatch.setattr(registry, "_CACHE_LOCK", asyncio.Lock())
        registry._save([dict(id=MODELS[0], zdr_required=True)])
        original = registry._path().read_bytes()
    seen = set()
    limited = []

    def endpoint(request):
        data = json.loads(request.content)
        assert not data["provider"]["allow_fallbacks"]
        assert "tools" not in data
        assert len(data["messages"]) == 1
        if temporary:
            assert data["provider"].get("zdr", False) == (data["model"] == MODELS[0])
        message = data["messages"][0]
        assert message["role"] == "user"
        pair = data["model"], message["content"]
        assert pair not in seen
        if reason == "temporary_429" and len(seen) == 1 and not limited:
            limited.append(pair)
            return httpx.Response(
                429,
                headers={"Retry-After": "60"},
                json={"error": {"code": 429, "message": "temporarily rate-limited"}},
            )
        seen.add(pair)
        event = dict(
            id="gen-stub",
            provider="Venice" if temporary else "fixture",
            model=data["model"],
            choices=[
                {
                    "delta": {"content": answers[message["content"]]},
                    "finish_reason": "length" if reason.endswith("length") else "stop",
                }
            ],
            usage=dict(
                prompt_tokens=21, completion_tokens=2, total_tokens=23, cost=0.0001
            ),
        )
        return httpx.Response(
            200, text="data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n"
        )

    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(endpoint), **kw),
    )
    if temporary:
        config = dict(**PLAN, temporary=True, reduced=True)
        preview = await client.post("plans", json=config)
        assert preview.status_code == 200, preview.text
        plan = preview.json()
        assert not seen
        assert chat._routes.get() is None
        body = {
            **approval(plan),
            **config,
            "stage": "series",
            "max_requests": plan["requests"],
            "max_usd": plan["estimated_usd"],
        }
        rate = "0.000002"
        assert (await client.post(RUN, json=body)).status_code == 409
        rate = "0.000001"
        assert (
            await client.post(RUN, json={**body, "max_requests": 2})
        ).status_code == 409
        assert not seen
        assert chat._routes.get() is None
        result = await client.post(RUN, json=body)
        if reason == "temporary_429":
            assert result.status_code == 502
            assert result.json()["detail"] == ("openrouter_http_429")
            report = (await client.get(RUN)).json()
            assert report["resumable"]
            assert report["requests"] == 1
            receipt = report["pending_request_id"]
            resume = dict(**config, resume_campaign="compare")
            assert (await client.post("plans", json=resume)).status_code == 409
            assert len(seen) == 1
            assert limited[0] not in seen
            path = rt._STATE / "requests" / (receipt + ".json")
            os.utime(path, (1, 1))
            quote = (await client.post("plans", json=resume)).json()
            assert quote["replace_429"] == receipt
            assert quote["remaining_requests"] == 47
            assert quote["max_requests"] == 49
            body.update(
                stage="full",
                approved_hash=quote["plan_hash"],
                max_requests=quote["max_requests"],
                max_usd=quote["max_usd"],
                replace_429=receipt,
            )
            result = await client.post(RUN, json=body)
            assert result.status_code == 200, result.text
            assert limited[0] in seen
            assert result.json()["rate_limit_receipt"] == receipt
            assert json.loads(path.read_text())["state"] == "pending"
        assert result.status_code == 200, result.text
        assert result.json()["status"] == (
            "blocked" if reason.endswith("length") else "completed"
        )
        assert len(seen) == (1 if reason.endswith("length") else plan["requests"])
        assert registry._path().read_bytes() == original
        assert chat._routes.get() is None
        return
    preview = await client.post("plans", json=PLAN)
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    assert plan["requests"] == 192
    assert not seen
    body = approval(plan)
    pilot = await client.post(RUN, json=body)
    assert pilot.status_code == 200, pilot.text
    if reason == "length":
        assert pilot.json()["status"] == "blocked"
        assert len(seen) == 1
        assert pilot.json()["issue"] == "token_limit"
        assert pilot.json()["rows"][0]["finish_reason"] == "length"
        assert pilot.json()["cost_usd"] == "0.0001"
        return
    assert pilot.json()["status"] == "pilot_complete"
    assert len(seen) == 2
    body.update(stage="full", max_requests=192)
    full = await client.post(RUN, json=body)
    assert full.status_code == 200, full.text
    report = full.json()
    assert report["status"] == "completed"
    assert report["requests"] == 192
    assert Decimal(report["cost_usd"]) == Decimal("0.0192")
    assert seen == {(m, r["user"]) for m in MODELS for r in manifest()}
    assert (await client.post(RUN, json=body)).json() == report
    assert (await client.get(RUN)).json() == report
    assert rt.selection() is None
    ledger = core.BudgetLedger(rt._STATE / "budget.sqlite").snapshot()
    assert len(ledger["reservations"]) == 192
    assert all(r["status"] == "settled" for r in ledger["reservations"])


async def test_api_denials(client, rig, monkeypatch):
    from venom_core.services import openrouter_chat

    monkeypatch.delattr(openrouter_chat, "quote_isolated", raising=False)
    assert (await client.post("plans", json=PLAN)).status_code == 503
    host = SimpleNamespace(quote_isolated=None, execute_isolated=None)
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    bad = await client.post("plans", json={"models": MODELS[:1] * 2})
    assert bad.status_code == 422
    directory = rig[0].store.root / "language-remote"
    directory.symlink_to(rig[0].store.root)
    body = approval({"plan_hash": "0" * 64})
    assert (await client.post(RUN, json=body)).status_code == 503
    assert (await client.get(RUN)).status_code == 404


@pytest.mark.parametrize("count", [1, 2])
async def test_discovery_free(client, monkeypatch, count):
    from venom_module_cooperation_lab.language.protocol import DISCOVERY_H6

    calls = []

    def quote(**request):
        assert request["user"] == DISCOVERY_H6
        assert request["max_tokens"] == 768
        return dict(provider="mock", estimated_usd="0", quote_hash="policy")

    async def execute(**request):
        calls.append(request["model"])
        return dict(
            receipt_id=request["request_id"],
            model=request["model"],
            provider="mock",
            cost_usd="0",
            text="private",
            usage=dict(prompt_tokens=21, completion_tokens=5),
        )

    host = SimpleNamespace(quote_isolated=quote, execute_isolated=execute)
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    config = dict(models=[m + ":free" for m in MODELS[:count]], discovery=True)
    plan = (await client.post("plans", json=config)).json()
    body = {**approval(plan), **config, "max_usd": "0"}
    result = await client.post(RUN, json=body)
    assert result.json()["status"] == "completed"
    assert "private" not in result.text
    assert (await client.post(RUN, json=body)).json() == result.json()
    history = await client.get("runs")
    assert "private" not in history.text
    assert history.json()["items"][0]["planned"] == count
    detail = await client.get(RUN + "/evidence")
    assert detail.headers["cache-control"] == "no-store"
    assert detail.json()["rows"][0]["text"] == "private"
    from venom_module_cooperation_lab.language.replay import decode, replay

    for fmt in ("csv", "json", "jsonl"):
        export = await client.get("../trials/openrouter/compare?fmt=" + fmt)
        summary = replay(decode(export.text, fmt))
        assert summary["outcome"] == result.json()["outcome"]
        assert summary["originals"] == count
        assert summary["differences"] == 0
    overview = (await client.get("../hypotheses")).json()
    rows = overview["groups"][0]["rows"]
    assert len(rows) == count
    assert rows[0]["answer"] == "unknown"
    assert "passed" not in rows[0]
    assert "private" not in (await client.get(RUN)).text
    assert (await client.get("runs/missing/evidence")).status_code == 404
    assert (
        await client.get(
            RUN + "/evidence", headers={"Origin": "https://external.example"}
        )
    ).status_code == 403
    assert calls == config["models"]


def test_optional_host_contract():
    from venom_core.services import openrouter_chat

    if not os.getenv("VENOM_CANDIDATE_SHA") and not hasattr(
        openrouter_chat, "quote_isolated"
    ):
        with pytest.raises(
            remote_api.LabError, match="openrouter_host_upgrade_required"
        ):
            remote_api._host()
        return
    host = remote_api._host()
    for name in (
        "quote_isolated",
        "execute_isolated",
        "temporary_routes",
        "verify_isolated_rate_limit",
    ):
        assert callable(getattr(host, name, None)), name


async def test_resume_after_partial_pilot(client, monkeypatch):
    from contextlib import nullcontext

    calls = []
    rate = "0.001"
    answers = {}
    for entry in manifest():
        case, _ = reference(entry["case"], entry["variant"])
        answers[entry["user"]] = " ".join(
            c.solution if entry["role"] == "B2" else c.meaning for c in case.criteria
        )

    def quote(**kwargs):
        return dict(provider="mock", estimated_usd=rate, quote_hash="route")

    async def execute(**kwargs):
        calls.append(kwargs["request_id"])
        if len(calls) == 1:
            assert (await client.post(RUN + "/stop")).status_code == 202
        return dict(
            receipt_id=kwargs["request_id"],
            model=kwargs["model"],
            provider="mock",
            cost_usd="0.0001",
            text=answers[kwargs["user"]],
            usage=dict(prompt_tokens=21, completion_tokens=5),
        )

    host = SimpleNamespace(
        quote_isolated=quote,
        execute_isolated=execute,
        temporary_routes=lambda models: nullcontext(),
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    config = dict(**PLAN, temporary=True, reduced=True)
    plan = (await client.post("plans", json=config)).json()
    body = dict(
        **config,
        stage="series",
        max_requests=48,
        max_usd=plan["max_usd"],
        approved_hash=plan["plan_hash"],
    )
    report = (await client.post(RUN, json=body)).json()
    assert report["status"] == "stopped"
    assert len(calls) == 1
    assert (await client.get("runs")).json()["items"][0]["resumable"]
    resume = dict(**config, resume_campaign="compare")
    rate = "0.002"
    assert (await client.post("plans", json=resume)).status_code == 409
    rate = "0.001"
    preview = (await client.post("plans", json=resume)).json()
    assert preview["remaining_requests"] == 47
    assert preview["remaining_usd"] == "0.047"
    assert preview["max_requests"] == 48
    assert preview["max_usd"] == "0.048"
    assert preview["plan_hash"] != plan["plan_hash"]
    assert len(calls) == 1
    body.update(stage="full", approved_hash=preview["plan_hash"], replace_429=None)
    assert (
        await client.post(RUN, json={**body, "max_usd": "0.047"})
    ).status_code == 409
    assert (await client.post("runs/different", json=body)).status_code == 409
    assert len(calls) == 1
    result = (await client.post(RUN, json=body)).json()
    assert result["status"] == "completed"
    assert not result["resumable"]
    assert (await client.post("plans", json=resume)).status_code == 409
    assert (await client.post(RUN, json=body)).status_code == 409
    assert len(set(calls)) == len(calls) == 48


@pytest.mark.parametrize(
    "outcome", ["ok", "unknown", "overrun", "not_sent", "invalid", "stop", "truncated"]
)
async def test_remote_path_dispatch(rig, monkeypatch, outcome):
    from dataclasses import replace
    from unittest.mock import AsyncMock

    from venom_module_cooperation_lab.errors import LabError
    from venom_module_cooperation_lab.language import path_budget, remote_path
    from venom_module_cooperation_lab.language.remote import RemoteError

    store = rig[0].store
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()),
        is_disconnected=AsyncMock(return_value=False),
    )
    step = remote_path.Step("vendor/first", "B", "read01", "read data")
    stop = asyncio.Event()
    calls = []

    def budget():
        return path_budget.summary(store, "openrouter", step.model)

    class NotSent(Exception):
        openrouter_not_sent = True

    def quote(**kwargs):
        return dict(provider="mock", quote_hash="quote", estimated_usd="0.06")

    async def execute(**kwargs):
        calls.append(kwargs)
        assert budget()["pending"]
        if outcome == "unknown":
            raise TimeoutError()
        if outcome == "not_sent":
            raise NotSent()
        return dict(
            model=kwargs["model"],
            provider="mock",
            confirmed_provider="mock",
            confirmed_model=kwargs["model"],
            receipt_id=kwargs["request_id"],
            text="ok",
            cost_usd="0.07" if outcome == "overrun" else "0.05",
            finish_reason="length" if outcome == "truncated" else "stop",
            usage={}
            if outcome == "invalid"
            else dict(prompt_tokens=2, completion_tokens=1),
        )

    host = SimpleNamespace(
        quote_isolated=quote, execute_isolated=execute, IsolatedNotSent=NotSent
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)

    async def dispatch(s):
        return await remote_path.execute_step(
            request, store, stop, s, remote_path.quote_step(s)["approved_hash"]
        )

    with pytest.raises(RemoteError):
        remote_path.quote_step(replace(step, stage="E"))
    with pytest.raises(LabError, match="language_plan_changed"):
        await remote_path.execute_step(request, store, stop, step, "bad")
    if outcome == "stop":
        stop.set()
    if outcome == "ok":
        assert (await dispatch(step))["text"] == "ok"
        with pytest.raises(LabError, match="path_budget_exhausted"):
            await dispatch(replace(step, ticket="next", stage="C"))
    else:
        errors = {
            "invalid": RemoteError,
            "unknown": TimeoutError,
            "not_sent": NotSent,
            "stop": NotSent,
            "truncated": RemoteError,
            "overrun": LabError,
        }
        with pytest.raises(
            errors[outcome], match="token_limit" if outcome == "truncated" else None
        ):
            await dispatch(step)
    assert budget()["calls"] == len(calls) == int(outcome != "stop")
    assert budget()["pending"] == (outcome in ("unknown", "invalid"))
    assert budget()["blocked"] == (outcome == "overrun")
    if outcome in ("unknown", "invalid"):
        with pytest.raises(LabError, match="path_budget_pending"):
            await dispatch(replace(step, ticket="retry"))
        assert len(calls) == 1
    if outcome in ("ok", "truncated"):
        assert budget()["usd"] == 0.05
        assert budget()["tokens"] == 3


async def test_r2e(client, monkeypatch):
    from contextlib import asynccontextmanager

    from venom_module_cooperation_lab.language import pilot_quote

    @asynccontextmanager
    async def temporary(models):
        yield

    calls = []

    async def execute(**kw):
        calls.append(kw)
        return dict(
            model=kw["model"],
            provider="mock",
            receipt_id=kw["request_id"],
            text="[]",
            finish_reason="stop",
            confirmed_model=True,
            confirmed_provider=True,
            usage=dict(prompt_tokens=20, completion_tokens=2),
            cost_usd="0.0001",
        )

    host = SimpleNamespace(
        temporary_routes=temporary,
        execute_isolated=execute,
        quote_isolated=lambda **_: dict(
            provider="mock", quote_hash="x", estimated_usd="0.001"
        ),
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    cfg = dict(model=pilot_quote.MODELS[0])
    plan = (await client.post("r2e", json=cfg)).json()
    assert plan["calls"] == 8
    assert not calls
    assert (
        await client.post("r2e", json=dict(cfg, approved_hash="0" * 64))
    ).status_code == 409
    body = dict(cfg, approved_hash=plan["digest"])
    for _ in range(2):
        result = (await client.post("r2e", json=body)).json()
        assert result["action"] == "stop_read"
    assert len(calls) == 2
    assert (await client.get("r2e")).json()[0] == result
