"""Exercise the language API with the real admission ledger and fake generation."""

import asyncio
from dataclasses import asdict, replace

import httpx
import pytest
from conftest import SPEC, FakeAdapter
from fastapi import FastAPI

from venom_module_cooperation_lab.api.routes import router
from venom_module_cooperation_lab.errors import LabError
from venom_module_cooperation_lab.runner import OWNER

BASE = "/api/v1/cooperation-lab/language"
CONFIG = {"models": [SPEC.model_id], "cases": ["stream"], "variants": ["free"]}
KEY = {"Idempotency-Key": "pilot1"}


@pytest.fixture
async def api(rig, monkeypatch):
    from venom_core.config import SETTINGS

    monkeypatch.setattr(SETTINGS, "FEATURE_COOPERATION_LAB", True)
    monkeypatch.setattr(SETTINGS, "RUNTIME_ADMISSION_ENABLED", True)
    generate = FakeAdapter.generate

    def complete(adapter, *args):
        result = generate(adapter, *args)
        if result.text == "Message from B":
            instruction = args[1][0].content
            values = (
                "now replace placeholder"
                if "render/schedule" not in instruction and "Fill _" not in instruction
                else "render text generating"
            )
            if "one label only" in instruction or "one token only" in instruction:
                values = next(
                    v
                    for v in values.split()
                    if v in instruction.split("only: ")[-1].splitlines()[0].split("/")
                )
            result = replace(result, text=values)
        return replace(result, stop_reason="stop")

    monkeypatch.setattr(FakeAdapter, "generate", complete)
    runner, adapters = rig
    spec = replace(SPEC, provider="ollama")
    runner.model_catalog = lambda: [spec]
    runner.store.put_document(
        "qualifications",
        spec.model_id,
        {**asdict(spec), "qualified": True, "receipt_id": "mock"},
        owner=OWNER,
    )
    app = FastAPI()
    app.include_router(router)
    app.state.cooperation_lab_runner = runner
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 4000)),
        base_url="http://localhost:8800" + BASE + "/",
    ) as client:
        caps = (await client.get("capabilities")).json()
        assert caps["ready"]
        assert not caps["runs"]
        assert len(caps["models"]) == 1
        service = app.state.cooperation_lab_language
        check = (await client.post("plans", json=CONFIG)).json()
        assert check["calls"] == 3
        assert not adapters
        yield client, service, {**CONFIG, "digest": check["digest"]}
        await service.close()


async def test_matrix_controls_and_idempotency(api, rig):
    client, service, body = api
    runner, adapters = rig
    for changes in (
        {"models": ["unknown"]},
        {"cases": ["bad"]},
        {"variants": ["pl", "pl"]},
        {"variants": ["w2"]},
    ):
        assert (await client.post("plans", json={**CONFIG, **changes})).is_error
    assert (await client.post("runs", json=body)).status_code == 422
    wrong = {**body, "digest": "0" * 64}
    assert (await client.post("runs", headers=KEY, json=wrong)).status_code == 409
    assert (await client.get("runs/absent")).status_code == 404
    first = await client.post("runs", headers=KEY, json=body)
    assert first.status_code == 202, first.text
    path = "runs/" + first.json()["id"]
    await service.task
    final = (await client.get(path)).json()
    assert final["status"] == "completed", final
    assert final["done"] == 3
    assert len(final["report"]["rows"]) == 1
    assert len(adapters) == 1
    assert all(a.closed for a in adapters)
    assert [r[0] for r in adapters[0].recorded] == ["A", "B", "B"]
    assert all(len(r[1]) == 1 for r in adapters[0].recorded)
    assert runner.admission.snapshot()["status"] == "available"
    assert (await client.post("runs", headers=KEY, json=body)).json() == final
    assert (await client.post("runs", headers=KEY, json=wrong)).status_code == 409
    assert (await client.post(path + "/resume")).status_code == 409
    assert (await client.get("capabilities")).json()["runs"][0]["id"] == final["id"]
    assert (await client.post(path + "/recover")).status_code == 409
    assert (await client.delete(path)).is_success
    assert not service.store.history()


@pytest.mark.parametrize("reason", ["storage_full", "disk_space_low"])
async def test_terminal_preserves_last_saved_receipt(api, monkeypatch, reason):
    _, service, body = api
    from venom_module_cooperation_lab.language.service import Start

    state = service.start(Start(**body), "quota")
    base = service.store.base
    original = base._space

    def full(reserve=0, *, reclaim=False):
        if not reclaim:
            raise LabError(reason, 507)
        return original(reserve, reclaim=True)

    monkeypatch.setattr(base, "_space", full)
    await service.task
    saved = service.store.get(state["id"])
    assert saved["status"] == "failed"
    assert saved["error"] == reason
    assert saved["done"] == 0
    assert not saved["results"]


async def test_stop_after_pending_receipt_and_resume(api, rig):
    client, service, body = api
    runner, adapters = rig
    factory = runner.adapter_factory

    def block(*args):
        adapter = factory(*args)
        adapter.block = True
        adapter.pause_timeout = None
        return adapter

    runner.adapter_factory = block
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    path = "runs/" + rid
    try:
        async with asyncio.timeout(2):
            while not adapters or not adapters[0].entered.is_set():
                await asyncio.sleep(0.005)
        busy = await client.post(
            "runs", headers={"Idempotency-Key": "other"}, json=body
        )
        assert busy.status_code == 409
        assert (await client.delete(path)).status_code == 409
        assert (await client.post(path + "/stop")).json()["status"] == "stopping"
    finally:
        for adapter in adapters:
            adapter.released.set()
    await service.task
    state = service.store.get(rid)
    assert state["done"] == 1
    assert state["status"] == "stopped"
    state.update(status="running", digest="old")
    service.store.save(state)
    service.store.recover()
    assert service.store.get(rid)["status"] == "stopped"
    assert (await client.post(path + "/resume")).status_code == 409
    state.update(status="stopped", digest=body["digest"])
    service.store.save(state)
    runner.adapter_factory = factory
    assert (await client.post(path + "/resume")).status_code == 202
    await service.task
    assert service.store.get(rid)["status"] == "completed"
    assert len(adapters) == 2


async def test_failure_retains_safe_error_and_releases(api, rig):
    client, service, body = api
    runner, adapters = rig
    factory = runner.adapter_factory

    def fail(*args):
        adapter = factory(*args)
        adapter.fail = LabError("artifact_missing")
        return adapter

    runner.adapter_factory = fail
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    await service.task
    row = service.snapshot(rid)
    assert row["error"] == "artifact_missing"
    assert row["status"] == "failed"
    assert adapters[0].closed
    assert runner.admission.snapshot()["status"] == "available"
    service.resume(rid)
    await service.close()
    assert service.snapshot(rid)["status"] == "stopped"


async def test_budget_and_individual_fields(api, rig):
    client, service, body = api
    _, adapters = rig
    for changes in ({"max_new_tokens": 193}, {"single_field": 1}):
        assert (
            await client.post("plans", json={**CONFIG, **changes})
        ).status_code == 422
    defaults = {**CONFIG, "max_new_tokens": 192, "single_field": False}
    assert (await client.post("plans", json=defaults)).json()["digest"] == body[
        "digest"
    ]
    options = {**CONFIG, "max_new_tokens": 768, "single_field": True}
    check = (await client.post("plans", json=options)).json()
    assert (check["calls"], check["comparisons"]) == (7, 1)
    assert (
        await client.post("runs", headers=KEY, json={**body, **options})
    ).status_code == 409
    payload = {**options, "digest": check["digest"]}
    first = await client.post("runs", headers=KEY, json=payload)
    assert first.status_code == 202
    await service.task
    final = (await client.post("runs", headers=KEY, json=payload)).json()
    assert final["done"] == 7
    assert len(final["report"]["rows"]) == 1
    assert all(r[2].max_new_tokens == 768 for r in adapters[0].recorded)


async def test_oversized_receipt_keeps_last_checkpoint(api, rig):
    client, service, body = api
    runner, adapters = rig
    runner.store.limits = replace(runner.store.limits, run_bytes=8192)
    factory = runner.adapter_factory

    def oversized(*args):
        adapter = factory(*args)
        adapter.responses = ["short", "x" * 8192]
        return adapter

    runner.adapter_factory = oversized
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    await service.task
    row = service.snapshot(rid)
    assert row["status"] == "failed"
    assert row["error"] == "payload_too_large"
    assert row["done"] == len(row["results"]) == 1
    assert adapters[0].closed
    assert runner.admission.snapshot()["status"] == "available"


@pytest.mark.parametrize("valid", [True, False])
async def test_hybrid_delivery(api, rig, valid):
    client, service, _ = api
    runner, _ = rig
    factory = runner.adapter_factory
    raw = '{"q03":30,"q01":60,"q02":15}' if valid else '{"q01":60}'

    def queues(*args):
        adapter = factory(*args)
        adapter.responses = [raw, "60s 15s 30s", "60 15 30"]
        return adapter

    runner.adapter_factory = queues
    config = {**CONFIG, "cases": ["scale_3"], "variants": ["hybrid_toon"]}
    check = (await client.post("plans", json=config)).json()
    body = {**config, "digest": check["digest"]}
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    await service.task
    row = service.snapshot(rid)
    assert row["status"] == ("completed" if valid else "stopped")
    sender = row["results"][row["steps"][0]["id"]]
    assert sender["raw_text"] == raw
    if valid:
        assert sender["text"] == "rows[3]{key,value}:\n  q03,30\n  q01,60\n  q02,15"
    else:
        assert sender["error"] == "invalid_queue_map"
        assert not sender["text"]


@pytest.mark.parametrize("valid", [True, False])
async def test_one_map_three_channels(api, rig, valid):
    import json

    from venom_module_cooperation_lab.language.cases import PAIRED
    from venom_module_cooperation_lab.language.hybrid import PAIRED_FORMATS
    from venom_module_cooperation_lab.language.references import reference

    client, service, _ = api
    runner, _ = rig
    factory = runner.adapter_factory
    key = "paired_workers_a"
    raw = json.dumps(PAIRED[key]) if valid else '{"index":2}'

    def maps(*args):
        adapter = factory(*args)
        adapter.responses = [raw] + ["8workers 2workers 4workers", "8 2 4"] * 3
        return adapter

    runner.adapter_factory = maps
    config = {**CONFIG, "cases": [key], "variants": list(PAIRED_FORMATS)}
    check = (await client.post("plans", json=config)).json()
    assert check["calls"] == 7
    assert check["comparisons"] == 3
    body = {**config, "digest": check["digest"]}
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    await service.task
    snapshot = service.snapshot(rid)
    if not valid:
        assert snapshot["status"] == "stopped"
        assert snapshot["done"] == 1
        assert snapshot["error"] == "invalid_map"
        assert (await client.post(f"runs/{rid}/resume")).status_code == 409
        return
    assert snapshot["status"] == "completed"
    rows = snapshot["report"]["rows"]
    assert len(rows) == 3
    assert {r["source"] for r in rows} == {"w1-00000"}
    for row in rows:
        assert row["map_exact"] is valid
        assert row["passed"] is valid
        if valid:
            variant = row["variant"]
            assert row["message"] == (
                raw
                if variant == "paired_map"
                else reference(key, variant.replace("paired_", "lib_"))[1]
            )
        else:
            assert row["message"] == ""
            assert row["errors"]["A"] == "invalid_map"


@pytest.mark.parametrize(
    "text,reason,code",
    [
        ("partial", "length", "token_limit"),
        (" ", "stop", "empty_response"),
        ("bad", "stop", "invalid_json"),
    ],
)
async def test_sender_failure_prevents_delivery(
    api, rig, monkeypatch, text, reason, code
):
    client, service, _ = api
    runner, adapters = rig
    generate = FakeAdapter.generate

    def broken(adapter, *args):
        return replace(generate(adapter, *args), text=text, stop_reason=reason)

    monkeypatch.setattr(FakeAdapter, "generate", broken)
    config = {**CONFIG, "variants": ["json"]}
    check = (await client.post("plans", json=config)).json()
    body = {**config, "digest": check["digest"]}
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    await service.task
    result = service.snapshot(rid)
    assert result["error"] == code
    assert result["status"] == "stopped"
    assert result["done"] == 1
    assert adapters[0].closed
    assert runner.admission.snapshot()["status"] == "available"


async def test_phone_history_only(rig, monkeypatch):
    from venom_core.api.transport_access import TransportAccessMiddleware
    from venom_core.config import SETTINGS

    origin = "https://192.168.1.10:3443"
    monkeypatch.setattr(SETTINGS, "VENOM_OPERATOR_ACCESS", "trusted_lan")
    monkeypatch.setattr(SETTINGS, "VENOM_LAN_ORIGINS", origin)
    monkeypatch.setattr(SETTINGS, "FEATURE_COOPERATION_LAB", True)
    app = FastAPI()
    app.include_router(router)
    app.add_middleware(TransportAccessMiddleware)
    app.state.cooperation_lab_runner = rig[0]
    headers = {
        "x-venom-proxy": "1",
        "x-venom-client-address": "192.168.1.20",
        "origin": origin,
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=origin + BASE + "/",
        headers=headers,
    ) as phone:
        caps = await phone.get("capabilities")
        assert caps.json()["read_only"]
        assert not caps.json()["ready"]
        summary = await phone.get("hypotheses")
        assert summary.json() == {"groups": [], "pending": [], "skipped": 0}
        assert summary.headers["cache-control"] == "no-store"
        assert (await phone.get("openrouter/runs")).status_code == 200
        assert (await phone.get("openrouter/runs/missing/evidence")).status_code == 404
        assert (await phone.get("runs/missing")).status_code == 404
        assert (await phone.post("plans", json=CONFIG)).status_code == 403
        assert (await phone.delete("runs/missing")).status_code == 403
        assert (
            await phone.get(
                "openrouter/runs", headers={"origin": "https://external.example"}
            )
        ).status_code == 403
        assert (
            await phone.get("capabilities", headers={"sec-fetch-site": "cross-site"})
        ).status_code == 403
        assert (
            await phone.get("capabilities", headers={"x-venom-client-address": ""})
        ).status_code == 403
        monkeypatch.setattr(SETTINGS, "VENOM_OPERATOR_ACCESS", "localhost")
        assert (await phone.get("openrouter/runs")).status_code == 403


async def test_hypotheses_uses_reduced_prompts_only(api, rig):
    runner, _ = rig
    factory = runner.adapter_factory

    def answers(*args):
        adapter = factory(*args)
        adapter.responses = ["8workers 2workers 4workers", "8 2 4"] * 6
        return adapter

    runner.adapter_factory = answers
    client, service, _ = api
    config = {
        **CONFIG,
        "cases": ["paired_pools_a", "paired_pools_b"],
        "variants": ["bench_map", "bench_tron", "bench_json"],
    }
    plan = (await client.post("plans", json=config)).json()
    run = (
        await client.post(
            "runs", headers=KEY, json={**config, "digest": plan["digest"]}
        )
    ).json()
    await service.task
    data = (await client.get("hypotheses")).json()
    assert data["groups"], (
        data,
        (await client.get("runs/" + run["id"])).json()["error"],
    )
    group = data["groups"][0]
    assert group["id"] == run["id"]
    assert not group["remote"]
    assert {row["case"] for row in group["rows"]} == {"paired_pools_a"}
    assert sorted(row["role"] for row in group["rows"]) == [
        "B1",
        "B1",
        "B2",
        "B2",
        "B2",
    ]


def test_hypothesis_direction_uses_saved_model_ids(monkeypatch):
    from venom_module_cooperation_lab.language import hypotheses

    def fake_report(steps, results):
        return {
            "rows": [
                dict(
                    sender="a",
                    receiver=receiver,
                    source=source,
                    case="stream",
                    variant="free",
                    passed=True,
                    understood=True,
                    tokens=8,
                )
                for receiver, source in (("a", "msg"), ("b", "msg"), ("a", ""))
            ]
        }

    monkeypatch.setattr(hypotheses, "report", fake_report)
    data = dict(
        steps=[],
        results={},
        identities={"a": {"artifact": "Alpha"}, "b": {"artifact": "Beta"}},
    )
    rows = hypotheses.local_rows(data, set())
    assert [(r["role"], r["sender"], r["model"]) for r in rows] == [
        ("H5", "Alpha", "Alpha"),
        ("H7", "Alpha", "Beta"),
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Oto odpowiedź\n**1. Decyzja:** TAK, ponieważ", "tak"),
        ("1. Decyzja: TAK, pod warunkiem", "tak"),
        ("1. Decyzja. TAK, pod warunkiem", "tak"),
        ("Decyzja: NIE", "nie"),
        ("NIE, nie zgadzam się", "nie"),
        ("Nie wiem, czy mogę się zgodzić", "unknown"),
        ("Decyzja: **NIE WIEM**", "unknown"),
        ("1. Nie jestem pewien", "unknown"),
        ("Nie mam pewności", "unknown"),
        ("2. Notacje: TAK", "unknown"),
        ("Zapis: TAK", "unknown"),
    ],
)
def test_h6_explicit_decision_header(text, expected):
    from venom_module_cooperation_lab.language.hypotheses import decision

    assert decision(text) == expected
