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
        for action in ("plan", "start"):
            assert (await phone.post("campaigns/" + action, json={})).status_code == 403
            assert (
                await phone.post("comparisons/" + action, json={})
            ).status_code == 403
        assert (await phone.get("comparisons")).json() == []
        assert (await phone.get("escalation")).json()["rows"] == []
        assert not caps.json()["ready"]
        summary = await phone.get("hypotheses")
        assert summary.json() == {"groups": [], "pending": [], "skipped": 0}
        assert summary.headers["cache-control"] == "no-store"
        assert (await phone.get("datasets")).status_code == 200
        missing = "datasets/v1-" + "0" * 64 + "/report.md"
        assert (await phone.get(missing)).status_code == 404
        assert (
            await phone.get("datasets", headers={"sec-fetch-site": "cross-site"})
        ).status_code == 403
        assert (await phone.get("openrouter/runs")).status_code == 200
        assert (await phone.get("openrouter/runs/missing/evidence")).status_code == 404
        assert (await phone.get("runs/missing")).status_code == 404
        assert (await phone.get("trials/local/missing?fmt=jsonl")).status_code == 404
        assert (await phone.get("trials/openrouter/missing")).status_code == 404
        assert (
            await phone.post("trials/local/missing/" + "a" * 64 + "/regrade")
        ).status_code == 403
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


async def test_local_original_scores_and_instructions(api, rig, monkeypatch):
    from venom_module_cooperation_lab.language import reports
    from venom_module_cooperation_lab.language.service import fingerprint

    client, service, body = api
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    await service.task
    saved = service.store.get(rid)
    assert saved["versions"]["scorer"] == "sal-w1-strict-v1"
    assert len(saved["templates"]) == saved["calls"] == 3
    for step, (_, messages, _) in zip(saved["steps"], rig[1][0].recorded, strict=True):
        result = saved["results"][step["id"]]
        content = saved["instructions"][result["prompt_sha256"]]
        assert content == messages[0].content
        assert fingerprint(content) == result["prompt_sha256"]
        assert result["original"]["issue"] is None
    expected = service.snapshot(rid)["report"]
    last = saved["results"][saved["steps"][-1]["id"]]
    assert last["original"]["passed"] == expected["rows"][0]["passed"]
    assert last["original"]["checks"] == expected["rows"][0]["patch_checks"]
    monkeypatch.setattr(reports, "_assessment", lambda *_: pytest.fail("regraded"))
    assert service.snapshot(rid)["report"] == expected
    assert service.store.get(rid) == saved
    del last["comparison"]
    service.store.save(saved)
    with pytest.raises(LabError, match="language_evidence_incomplete"):
        service.snapshot(rid)


async def test_pre_r1b_local_read_is_non_mutating(api):
    from venom_module_cooperation_lab.language.service import Matrix

    client, service, body = api
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    await service.task
    saved = service.store.get(rid)
    expected = service.snapshot(rid)["report"]
    assert expected.pop("outcome")["criterion_met"] is True
    for field in ("versions", "templates", "instructions", "research"):
        del saved[field]
    for result in saved["results"].values():
        del result["original"]
        result.pop("comparison", None)
    saved["digest"] = service.preview(Matrix(**CONFIG), legacy=True)["digest"]
    service.store.save(saved)
    assert service.snapshot(rid)["report"] == expected
    rows = (await client.get(f"trials/local/{rid}")).json()
    assert len(rows) == 3
    assert all(r["original"] is None and r["instruction"] is None for r in rows)
    assert service.store.get(rid) == saved


async def test_resume_rejects_modified_instructions(api, rig):
    client, service, body = api
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    await service.task
    saved = service.store.get(rid)
    saved["status"] = "stopped"
    saved["instructions"][next(iter(saved["templates"].values()))] = "changed"
    service.store.save(saved)
    with pytest.raises(LabError, match="language_plan_changed"):
        service.resume(rid)
    assert len(rig[1]) == 1


@pytest.mark.parametrize("limit", [None, 1])
async def test_local_research_lock(api, rig, limit):
    client, service, _ = api
    study = dict(
        hypothesis="PL vs EN",
        baseline="en",
        candidate="pl",
        direction="at_least",
        threshold_pp=0,
        min_cases=1,
        max_calls=limit,
    )
    config = {**CONFIG, "variants": ["en", "pl"], "research": study}
    preview = (await client.post("plans", json=config)).json()
    assert preview["research"]["evaluation_cases"] == ["stream"]
    body = {**config, "digest": preview["digest"]}
    changed = {**body, "research": {**study, "threshold_pp": 1}}
    assert (await client.post("runs", headers=KEY, json=changed)).status_code == 409
    assert not rig[1]
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    await service.task
    saved = service.snapshot(rid)
    assert saved["research"] == preview["research"]
    outcome = saved["report"]["outcome"]
    from venom_module_cooperation_lab.language.replay import replay

    assert (
        replay((await client.get(f"trials/local/{rid}")).json())["outcome"] == outcome
    )
    if limit:
        assert saved["done"] == 1
        assert saved["error"] == "research_limit_reached"
        assert outcome["criterion_met"] is None
        with pytest.raises(LabError, match="research_limit_reached"):
            service.resume(rid)
    else:
        assert saved["status"] == "completed", saved["error"]
        assert outcome["cases"] == 1
        assert outcome["criterion_met"] == (outcome["value"] >= 0)
        record = service.store.get(rid)
        record["status"] = "stopped"
        record["research"]["threshold_pp"] = 1
        service.store.save(record)
        with pytest.raises(LabError, match="language_plan_changed"):
            service.resume(rid)


async def test_invalid_research_pair(api):
    client, _, _ = api
    study = dict(
        hypothesis="JSON vs EN",
        baseline="en",
        candidate="json",
        direction="at_least",
        threshold_pp=0,
        min_cases=1,
    )
    assert (
        await client.post("plans", json={**CONFIG, "research": study})
    ).status_code == 422


async def test_trial_exports_and_regrade(api, rig, monkeypatch):
    import csv
    import io
    import json

    from venom_module_cooperation_lab.language import trials

    client, service, body = api
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    await service.task
    saved = service.store.get(rid)
    path = f"trials/local/{rid}"
    rows = (await client.get(path)).json()
    assert len(rows) == len({r["trial_id"] for r in rows}) == 3
    assert [r["step"]["role"] for r in rows] == ["A", "B1", "B2"]
    for row in rows:
        assert row["instruction"]
        assert trials.replay_trial(row) == row["original"]
    target = rows[-1]
    action = path + "/" + target["trial_id"] + "/regrade"
    assert (await client.post(path + "/" + "0" * 64 + "/regrade")).status_code == 404
    assert (
        await client.post(action, headers={"sec-fetch-site": "cross-site"})
    ).status_code == 403
    first = await client.post(action)
    assert first.status_code == 201
    assert first.json()["score"] == target["original"]
    monkeypatch.setattr(trials, "versions", lambda: {"scorer": "test-v2"})
    monkeypatch.setattr(trials, "original_score", lambda *_: {"passed": False})
    second = (await client.post(action)).json()
    assert second["scorer"] == "test-v2"
    assert second["id"] != first.json()["id"]
    assert service.store.get(rid) == saved
    assert len(rig[1]) == 1
    exported = await client.get(path + "?fmt=json")
    assert "attachment" in exported.headers["content-disposition"]
    assert exported.headers["cache-control"] == "no-store"
    decoded = exported.json()
    assert decoded[-1] == {**target, "reviews": [first.json(), second]}
    lines = (await client.get(path + "?fmt=jsonl")).text.splitlines()
    assert [json.loads(line) for line in lines] == decoded
    csv_data = (await client.get(path + "?fmt=csv")).text
    assert [
        {k: json.loads(v) for k, v in row.items()}
        for row in csv.DictReader(io.StringIO(csv_data))
    ] == decoded
    with pytest.raises(LabError, match="trial_changed"):
        trials.replay_trial({**target, "instruction": "changed"})
    saved["instructions"].clear()
    service.store.save(saved)
    assert (await client.get(path)).status_code == 409
    service.store.delete(rid)
    assert (await client.get(path)).status_code == 404
    assert (
        not service.store.base._connection()
        .execute("SELECT 1 FROM language_reviews")
        .fetchone()
    )


@pytest.mark.parametrize("fmt", ["json", "jsonl", "csv"])
async def test_replay_file(api, fmt, tmp_path, monkeypatch, capsys):
    import json

    from venom_module_cooperation_lab.language.replay import decode, main, replay

    client, service, body = api
    rid = (await client.post("runs", headers=KEY, json=body)).json()["id"]
    await service.task
    file = tmp_path / f"export.{fmt}"
    result = await client.get(f"trials/local/{rid}?fmt={fmt}")
    file.write_bytes(result.content)
    rows = decode(result.text, fmt)
    service.store.delete(rid)
    monkeypatch.setattr("sys.argv", ["replay", str(file)])
    main()
    outcome = json.loads(capsys.readouterr().out)
    assert outcome["originals"] == outcome["receipts"] == 3
    assert outcome["differences"] == 0
    pair = rows[-1]["comparison"]
    pair["passed"] = not pair["passed"]
    from venom_module_cooperation_lab.language.service import fingerprint

    rows[-1]["trial_id"] = fingerprint(
        {
            k: v
            for k, v in rows[-1].items()
            if k not in ("trial_id", "reviews", "snapshot")
        }
    )
    assert replay(rows)["differences"] == 1
    pair["passed"] = not pair["passed"]
    assert outcome["b2"] == 1
    assert outcome["passed_b2"] == int(rows[-1]["comparison"]["passed"])
    assert outcome["outcome"]["criterion_met"] is True
    with pytest.raises(ValueError, match="incomplete_export"):
        replay(rows[:-1])
    with pytest.raises(ValueError, match="incomplete_export"):
        replay([rows[0], rows[0], rows[2]])
    with pytest.raises(ValueError, match="mixed_exports"):
        replay([{**rows[0], "run_id": "mixed"}, *rows[1:]])
    file.write_text("invalid")
    with pytest.raises(SystemExit):
        main()


W2 = {
    "models": [SPEC.model_id],
    "cases": ["route1", "route2", "route3"],
    "variants": ["en", "json", "hex"],
    "w2_seed": 0,
}


async def test_channel_smoke(api, monkeypatch):
    import json

    from venom_module_cooperation_lab.language import channel
    from venom_module_cooperation_lab.language.replay import decode, replay

    client, service, _ = api
    for changes in (
        {"models": [SPEC.model_id] * 2},
        {"variants": ["en"]},
        {"single_field": True},
    ):
        assert (await client.post("plans", json={**W2, **changes})).status_code == 422
    plan = (await client.post("plans", json=W2)).json()
    assert plan["calls"] == 45
    assert plan["comparisons"] == 36
    assert plan["api_cost_usd"] == 0
    body = {**W2, "digest": plan["digest"]}
    assert (
        await client.post("runs", headers=KEY, json={**body, "w2_seed": 1})
    ).status_code == 409
    assert plan["versions"] == channel.versions(channel.PROTOCOL)
    assert plan["research"]["qualification"]["strict_required"]["source"] == 3
    steps = channel.schedule(SPEC.model_id, 0)
    assert len({s["key"] for s in steps}) == 3
    assert [s["role"] for s in steps] == ["A"] * 9 + ["B"] * 36
    generate = FakeAdapter.generate
    calls = []
    resets = []
    monkeypatch.setattr(FakeAdapter, "reset", lambda self: resets.append(1))

    def respond(adapter, role, messages, params, deadline):
        step = steps[len(calls)]
        assert len(messages) == 1
        assert role == step["role"]
        assert len(resets) == len(calls) + 1
        prompt = messages[0].content
        result = generate(adapter, role, messages, params, deadline)
        calls.append(prompt)
        if role == "A":
            assert prompt.endswith(step["key"])
            text = channel.reference(step)
        else:
            header, msg = prompt.split("\nMessage:\n")
            assert json.loads(step["key"])["code"] not in header
            if step["channel"] == "empty":
                assert not msg
                text = "unknown"
            else:
                obj = channel._parse(step["variant"], msg)
                assert (obj != json.loads(step["key"])) == (
                    step["channel"] == "swapped"
                )
                text = json.dumps({**obj, "return": obj["route"][::-1]})
        return replace(result, text=text)

    monkeypatch.setattr(FakeAdapter, "generate", respond)
    run = (await client.post("runs", json=body, headers=KEY)).json()
    rid = run["id"]
    path = "runs/" + rid
    await client.post(path + "/stop")
    await service.task
    saved = (await client.get(path)).json()
    assert saved["status"] == "stopped"
    assert (await client.post(path + "/resume")).status_code == 202
    await service.task
    final = (await client.get(path)).json()
    assert final["status"] == "completed", (final["error"], len(calls))
    assert final["done"] == len(calls) == 45
    assert final["report"]["actual_tokens"] == 1260
    for variant in final["report"]["channel"]:
        assert variant["tokens_per_success"] == 140
        assert variant["message_tokens"] == 24
        assert variant["exchange_tokens"] == 168
        for key, metric in variant["channels"].items():
            assert metric["passed"] == (0 if key in {"empty", "swapped"} else 3)
            assert metric["semantic_passed"] == metric["passed"]
            assert metric["fenced"] == 0
            if key == "swapped":
                assert metric["source_passed"] == metric["source_semantic_passed"] == 3
            assert metric["attempted"] == 3
            if key == "empty":
                assert metric["accuracy"] is None
    assert not (await client.get("hypotheses")).json()["groups"]
    archive = "trials/local/" + rid
    for fmt in ("json", "jsonl", "csv"):
        response = await client.get(archive + "?fmt=" + fmt)
        rows = decode(response.text, fmt)
        summary = replay(rows)
        assert summary["differences"] == 0
        assert summary["report"] == final["report"]
    review = await client.post(archive + "/" + rows[0]["trial_id"] + "/regrade")
    assert review.json()["scorer"] == channel.SCORER
    final["instructions"][rows[-1]["prompt_sha256"]] += "leak"
    service.store.save(final)
    assert (await client.get(path)).status_code == 409


def test_channel_grading():
    from venom_module_cooperation_lab.language import channel

    steps = channel.schedule("test", 123)
    for step in steps[:9]:
        text = channel.reference(step)
        assert channel.score(step, {"text": text})["passed"]
        assert not channel.score(step, {"text": text + "!"})["passed"]
    assert channel._parse("hex", "303132337c417c427c43")["code"] == "0123"
    assert not channel.score(
        {**steps[0], "variant": "json"}, {"text": '{"code":1,"code":2}'}
    )["checks"]["syntax"]
    with pytest.raises(LabError):
        channel.verify(steps, {"unknown": {}}, {})
    assert channel.report(steps, {})["channel"][0]["tokens_per_success"] is None


async def test_w2_truncated_stops_before_receiver(api, monkeypatch):
    client, service, _ = api
    original = FakeAdapter.generate

    def truncate(adapter, *args):
        return replace(original(adapter, *args), stop_reason="max_tokens")

    monkeypatch.setattr(FakeAdapter, "generate", truncate)
    plan = (await client.post("plans", json=W2)).json()
    run = (
        await client.post("runs", headers=KEY, json={**W2, "digest": plan["digest"]})
    ).json()
    await service.task
    saved = service.snapshot(run["id"])
    assert saved["done"] == 1
    assert saved["error"] == "token_limit"
    assert (await client.post("runs/" + run["id"] + "/resume")).status_code == 409
    saved["steps"][0]["key"] = "modified"
    service.store.save(saved)
    with pytest.raises(LabError):
        service.snapshot(run["id"])


def test_w2_versions_and_diagnostics():
    import json

    from venom_module_cooperation_lab.language import channel

    old = channel.schedule("m", 42, channel.V1)
    new = channel.schedule("m", 42)
    assert [s["id"] for s in old] == [s["id"] for s in new]
    assert "qualification" not in channel.freeze("m", 42, channel.V1)
    i = next(i for i, s in enumerate(new) if s["channel"] == "swapped")
    step = new[i]
    data = json.loads(step["source_key"])
    text = json.dumps({**data, "return": data["route"][::-1]})
    wrapped = {"text": "```json\n" + text + "\n```"}
    assert "First character" in channel.render(step, "")
    assert "First character" not in channel.render(old[i], "")
    assert "source_passed" not in channel.score(old[i], wrapped)
    grade = channel.score(step, wrapped)
    assert not grade["passed"]
    assert not grade["semantic_passed"]
    assert grade["fenced"]
    assert grade["source_semantic_passed"]
    assert not grade["source_passed"]
    assert channel.score(step, {"text": text})["source_passed"]
    for bad in (
        {"text": "prefix" + wrapped["text"]},
        dict(wrapped, error="timeout"),
        {"text": "```json\n" + wrapped["text"] + "\n```"},
    ):
        assert not channel.score(step, bad)["source_semantic_passed"]
    pair = dict(step, key=step["source_key"], channel="pair")
    assert channel.score(pair, wrapped)["semantic_passed"]
    assert not channel.score(pair, wrapped)["passed"]
    assert "fenced" not in channel.report(old, {})["channel"][0]["channels"]["pair"]


@pytest.mark.parametrize("profile", ["pilot", "hex"])
async def test_w2_profiles(api, profile):
    from venom_module_cooperation_lab.language import channel, hex_diag
    from venom_module_cooperation_lab.language.replay import replay

    client, service, _ = api
    pilot = profile == "pilot"
    cfg = dict(
        W2,
        w2_profile=profile,
        cases=channel.PILOT_CASES if pilot else ["hex1", "hex2", "hex3"],
        variants=["en", "json"] if pilot else ["ascii", "utf8"],
    )
    assert (
        await client.post("plans", json=dict(cfg, cases=["wrong"]))
    ).status_code == 422
    plan = (await client.post("plans", json=cfg)).json()
    assert (
        plan["calls"] == plan["research"]["stop"]["max_calls"] == (600 if pilot else 12)
    )
    assert plan["protocol"] == (channel.PILOT if pilot else hex_diag.PROTOCOL)
    steps = channel.schedule(SPEC.model_id, 0, plan["protocol"])
    assert len({s["id"] for s in steps}) == plan["calls"]
    if pilot:
        assert len({s["key"] for s in steps}) == 20
        assert {s["repeat"] for s in steps} == {"1", "2", "3"}
        for s in steps[120:]:
            assert s["role"] == "B"
            assert s["key"] != s.get("source_key")
    run = (
        await client.post("runs", headers=KEY, json=dict(cfg, digest=plan["digest"]))
    ).json()
    await service.task
    saved = (await client.get("runs/" + run["id"])).json()
    assert saved["status"] == "completed", (saved["done"], saved["error"])
    rows = (await client.get("trials/local/" + run["id"])).json()
    assert len(rows) == plan["calls"]
    summary = replay(rows)
    assert summary["differences"] == 0
    assert summary["report"] == saved["report"]
    if pilot:
        from venom_module_cooperation_lab.language.pilot_analysis import paired

        analysis = paired(rows)
        assert analysis["cases"] == 20
        assert analysis["json_saving_pct"] is None
        with pytest.raises(ValueError):
            paired(rows[:-1])
        assert len(saved["report"]["channel"]) == 2
        for variant in saved["report"]["channel"]:
            for m in variant["channels"].values():
                assert m["planned"] == m["attempted"] == 60


async def test_w2_relations(api):
    from venom_module_cooperation_lab.language import l2
    from venom_module_cooperation_lab.language.replay import replay

    client, service, _ = api
    cfg = dict(
        W2,
        w2_profile="relations",
        w2_repeat=2,
        max_new_tokens=768,
        cases=l2.CASES,
        variants=l2.FORMATS,
    )
    for change in (dict(w2_repeat=0), dict(max_new_tokens=192), dict(variants=["en"])):
        assert (await client.post("plans", json=dict(cfg, **change))).status_code == 422
    plan = (await client.post("plans", json=cfg)).json()
    assert plan["calls"] == 500
    assert plan["comparisons"] == 400
    run = (
        await client.post("runs", headers=KEY, json=dict(cfg, digest=plan["digest"]))
    ).json()
    await service.task
    saved = (await client.get("runs/" + run["id"])).json()
    assert saved["status"] == "completed"
    rows = (await client.get("trials/local/" + run["id"])).json()
    assert len(rows) == 500
    summary = replay(rows)
    assert summary["differences"] == 0
    assert summary["report"] == saved["report"]

    probe = (await client.post("plans", json=READ)).json()
    assert [b["run_id"] for b in probe["basis"]] == [run["id"]]


READ = dict(
    W2,
    w2_profile="read",
    w2_seed=20261222,
    cases=["read01"],
    variants=["en", "json", "toon", "csv", "kv"],
    max_new_tokens=768,
)


async def test_w2_read_budget_and_reuse(api, rig):
    from venom_module_cooperation_lab.language import path_budget
    from venom_module_cooperation_lab.language.replay import replay

    client, service, _ = api
    _, adapters = rig
    plan = (await client.post("plans", json=READ)).json()
    assert plan["calls"] == 5
    assert not plan["basis"]
    assert plan["budget"]["calls"] == 0
    assert not plan["blocked"]
    body = dict(READ, digest=plan["digest"])
    run = (await client.post("runs", headers=KEY, json=body)).json()
    await service.task
    saved = (await client.get("runs/" + run["id"])).json()
    assert saved["status"] == "completed", saved.get("error")
    assert saved["budget"]["calls"] == 5
    assert saved["budget"]["tokens"] == saved["report"]["actual_tokens"]
    assert saved["decision"]["stage"] == "D"
    rows = (await client.get("trials/local/" + run["id"])).json()
    assert replay(rows)["report"] == saved["report"]
    again = (await client.post("plans", json=READ)).json()
    assert again["calls"] == 0
    assert again["reuse"] == run["id"]
    assert (
        await client.post("runs", headers={"Idempotency-Key": "newkey"}, json=body)
    ).json()["id"] == run["id"]
    assert sum(len(a.recorded) for a in adapters) == 5
    other = dict(READ, w2_seed=100)
    fresh = (await client.post("plans", json=other)).json()
    assert fresh["calls"] == 5
    assert not fresh["blocked"]
    path_budget.reserve(
        service.store.base, "ollama", SPEC.model_id, "C", "unknown", 8192
    )
    assert (await client.post("plans", json=other)).json()["blocked"]
    assert (
        await client.post(
            "runs",
            headers={"Idempotency-Key": "blocked"},
            json=dict(other, digest=fresh["digest"]),
        )
    ).status_code == 409


async def test_w2_read_selection_and_frozen_basis(api, monkeypatch):
    from venom_module_cooperation_lab.language import adaptive, read_probe

    _, service, _ = api
    steps = read_probe.schedule(SPEC.model_id, 12)
    results = {
        s["id"]: {
            "original": {"checks": {"schema": True}, "passed": True},
            "input_tokens": 1,
            "output_tokens": 1,
        }
        for s in steps
    }
    formats = {
        v: dict(sender=int(v != "toon"), planned=1, exchange_tokens=n)
        for n, v in enumerate(["toon", "csv", "kv", "json", "en"])
    }
    basis = [dict(formats=formats)]
    found = dict(
        id="old", digest="old_digest", steps=steps, results=results, basis=basis
    )
    monkeypatch.setattr(adaptive, "_evidence", lambda *_: ([], found))
    reused = adaptive.preview(service, {}, steps)
    assert reused["basis"] == basis
    assert reused["decision"]["variants"] == ["en", "csv", "kv"]
    assert reused["decision"]["planned_calls"] == 6
    assert reused["decision"]["diagnostics"] == {"toon": "diagnose_sender"}
    assert adaptive.next_plan([], found)["stage"] == "D"
    results["read01-en-reference"]["original"]["passed"] = False
    assert adaptive.next_plan(basis, found)["planned_calls"] == 0


async def test_w2_split_budget_and_reuse(api, monkeypatch):
    from venom_module_cooperation_lab.language import adaptive, split_probe
    from venom_module_cooperation_lab.language.replay import replay

    client, service, _ = api
    cfg = dict(
        READ, w2_profile="split", cases=split_probe.CASES, variants=split_probe.FORMATS
    )
    assert (await client.post("plans", json=cfg)).status_code == 409
    plan = (await client.post("plans", json=READ)).json()
    await client.post("runs", headers=KEY, json=dict(READ, digest=plan["digest"]))
    await service.task
    monkeypatch.setattr(
        adaptive,
        "next_plan",
        lambda *_: dict(
            stage="C",
            variants=split_probe.FORMATS,
            tasks=list(split_probe.TASKS),
            planned_calls=6,
        ),
    )
    plan = (await client.post("plans", json=cfg)).json()
    assert plan["calls"] == 6
    assert plan["budget"]["calls"] == 5
    run = (
        await client.post(
            "runs",
            headers={"Idempotency-Key": "split123"},
            json=dict(cfg, digest=plan["digest"]),
        )
    ).json()
    await service.task
    saved = (await client.get("runs/" + run["id"])).json()
    assert saved["status"] == "completed"
    assert saved["budget"]["stages"] == dict(B=5, C=6, D=0, E=0)
    assert saved["decision"]["stage"] == "D"
    rows = (await client.get("trials/local/" + run["id"])).json()
    assert replay(rows)["report"] == saved["report"]
    again = (await client.post("plans", json=cfg)).json()
    assert again["calls"] == 0
    assert again["reuse"] == run["id"]

    close = dict(
        READ, w2_profile="close", cases=["close01"], variants=["en", "kv", "csv"]
    )
    assert (await client.post("plans", json=close)).status_code == 409
    monkeypatch.setattr(
        adaptive,
        "split_decision",
        lambda *_: dict(variants=["en", "kv"], diagnostics={"csv": ["route_only"]}),
    )
    plan = (await client.post("plans", json=close)).json()
    assert plan["calls"] == 6
    run = (
        await client.post(
            "runs",
            headers={"Idempotency-Key": "close123"},
            json=dict(close, digest=plan["digest"]),
        )
    ).json()
    await service.task
    saved = (await client.get("runs/" + run["id"])).json()
    assert saved["status"] == "completed"
    assert saved["budget"]["stages"] == dict(B=5, C=8, D=4, E=0)
    assert saved["decision"]["stage"] == "closed"
    rows = (await client.get("trials/local/" + run["id"])).json()
    assert replay(rows)["report"] == saved["report"]
    again = (await client.post("plans", json=close)).json()
    assert again["calls"] == 0
    assert again["reuse"] == run["id"]


async def test_r3_laws(api):
    from venom_module_cooperation_lab.language.replay import decode, replay

    client, service, _ = api
    cfg = {
        **W2,
        "w2_profile": "laws",
        "cases": ["laws01"],
        "variants": ["blind", "named", "full", "anonymous"],
    }
    assert (await client.get("capabilities")).json()["r3_laws"]
    for change in ({"variants": ["full"]}, {"w2_seed": None}, {"max_new_tokens": 768}):
        assert (await client.post("plans", json={**cfg, **change})).status_code == 422
    plan = (await client.post("plans", json=cfg)).json()
    assert plan["calls"] == 34
    assert plan["api_cost_usd"] == 0
    assert plan["research"]["qualification"]["verdict"] == "exploratory"
    body = dict(cfg, digest=plan["digest"])
    assert (
        await client.post("runs", json=dict(body, w2_seed=1), headers=KEY)
    ).status_code == 409
    rid = (await client.post("runs", json=body, headers=KEY)).json()["id"]
    await service.task
    saved = (await client.get("runs/" + rid)).json()
    assert saved["status"] == "completed", saved["error"]
    assert saved["done"] == 34
    rows = decode((await client.get("trials/local/" + rid + "?fmt=json")).text, "json")
    verified = replay(rows)
    assert not verified["differences"]
    assert verified["report"] == saved["report"]


async def test_r4_turing(api, monkeypatch):
    import json
    from hashlib import sha256

    from venom_module_cooperation_lab.language import turing as t
    from venom_module_cooperation_lab.language.replay import decode, replay

    client, service, _ = api
    cfg = {**W2, "w2_profile": "turing", "cases": ["turing01"], "variants": t.FORMATS}
    assert not (await client.get("capabilities")).json()["r4_turing"]
    assert (await client.post("plans", json=cfg)).status_code == 409
    pairs = [
        [[f"utterance {i}-{j}-{k}" for k in range(6)] for j in range(2)]
        for i in range(4)
    ]
    raw = json.dumps(pairs).encode()
    file = service.store.base.root / t.FILE
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(raw)
    monkeypatch.setattr(t, "SHA", sha256(raw).hexdigest())
    monkeypatch.setattr(
        t,
        "PREFIXES",
        [
            [sha256(json.dumps(x[:n]).encode()).hexdigest() for n in (2, 6)]
            for pair in pairs
            for x in pair
        ],
    )
    assert (await client.get("capabilities")).json()["r4_turing"]
    steps = t.schedule("model", 0)
    assert len(steps) == len({s["id"] for s in steps}) == 32
    for s in steps:
        if s["variant"] == "ab":
            reverse = next(
                b
                for b in steps
                if b["variant"] == "ba"
                and b["turns"] == s["turns"]
                and b["cluster"] == s["cluster"]
            )
            assert s["key"] != reverse["key"]
            assert (
                json.loads(t.payload(file.parent, s))
                == json.loads(t.payload(file.parent, reverse))[::-1]
            )
    with pytest.raises(LabError):
        t.render(steps[0], "[]")
    with pytest.raises(LabError):
        t.render(steps[0], '[["tampered"]]')
    assert (
        t.score({"key": "M", "variant": "single"}, {"text": "H"})["issue"]
        == "incorrect"
    )
    assert t.score({"key": "", "variant": "single"}, {"text": "H"})["passed"] is None
    assert t.score(steps[0], {"text": "unknown"})["issue"] == "refusal"
    assert t.score(steps[0], {"text": steps[0]["key"]})["passed"]
    assert t.score(steps[0], {"text": "B" if steps[0]["key"] == "A" else "A"})["issue"]
    plan = (await client.post("plans", json=cfg)).json()
    assert plan["calls"] == 32
    rid = (
        await client.post("runs", json=dict(cfg, digest=plan["digest"]), headers=KEY)
    ).json()["id"]
    await service.task
    file.write_bytes(b"changed")
    saved = (await client.get("runs/" + rid)).json()
    assert saved["status"] == "completed", saved["error"]
    rows = decode((await client.get("trials/local/" + rid + "?fmt=json")).text, "json")
    assert replay(rows)["report"] == saved["report"]


@pytest.mark.parametrize("cut", [False, True])
async def test_r5_live(api, monkeypatch, cut):
    import json

    from venom_module_cooperation_lab.language import live
    from venom_module_cooperation_lab.language.replay import decode, replay

    client, service, _ = api
    first = service.models()[0]
    second = dict(
        first, artifact="second", model_id="other", digest="other", architecture="other"
    )
    monkeypatch.setattr(service, "models", lambda: [first, second])
    monkeypatch.setattr(
        service.runner, "adapter_factory", lambda model, lease: FakeAdapter(lease)
    )
    cfg = {
        **W2,
        "models": [SPEC.model_id, "other"],
        "w2_profile": "live",
        "max_new_tokens": 768,
        "cases": ["live01"],
        "variants": live.FORMATS,
    }
    for change in (
        {"models": [SPEC.model_id] * 2},
        {"models": [SPEC.model_id]},
        {"variants": ["plain"]},
    ):
        assert (await client.post("plans", json={**cfg, **change})).status_code == 422
    plan = (await client.post("plans", json=cfg)).json()
    assert plan["calls"] == 64
    assert plan["comparisons"] == 24
    steps = live.schedule(plan["research"])
    generate = FakeAdapter.generate
    calls = []

    def answer(adapter, role, messages, params, deadline):
        step = steps[len(calls)]
        data = json.loads(messages[0].content.splitlines()[-1])
        task = step["task"]
        assert (
            len(data)
            == 2 * int(step["turns"]) - {"question": 2, "answer": 1, "judge": 0}[task]
        )
        assert all(
            text.startswith(step["case"] + "-") and "judge" not in text
            for _, text in data
        )
        calls.append(step)
        result = generate(adapter, role, messages, params, deadline)
        if cut and len(calls) == 44:
            return replace(
                result, text="50 0 0 extra", stop_reason="length", output_tokens=768
            )
        return replace(result, text="50 0 0" if role == "B" else step["id"])

    monkeypatch.setattr(FakeAdapter, "generate", answer)
    rid = (
        await client.post("runs", json=dict(cfg, digest=plan["digest"]), headers=KEY)
    ).json()["id"]
    await service.task
    saved = (await client.get("runs/" + rid)).json()
    if cut:
        assert saved["can_continue_judging"]
        assert saved["done"] == 44
        assert (await client.post(f"runs/{rid}/resume")).status_code == 202
        await service.task
        saved = (await client.get("runs/" + rid)).json()
        assert sum(r["errors"] for r in saved["report"]["live_summary"]) == 1
    assert saved["status"] == "completed", (saved["error"], len(calls))
    response = await client.get("profiles")
    assert response.headers["cache-control"] == "no-store"
    cards = response.json()["profiles"]
    assert len(cards) == 2
    assert "_samples" not in response.text
    assert "_scope" not in response.text
    for card in cards:
        metrics = {e["metric"]: e for e in card["evidence"]}
        assert metrics["r5_valid"]["total"] == 12
        assert metrics["r5_human"]["common"][0]["total"] == 12 - int(cut)
        assert metrics["r5_repeat"]["units"] == 2
        assert metrics["r5_human"]["value"] == 0
    assert len(calls) == 64
    assert all(
        r["ties"] == r["valid"] and r["brier"] == 0.25
        for r in saved["report"]["live_summary"]
    )
    rows = decode((await client.get("trials/local/" + rid + "?fmt=json")).text, "json")
    assert replay(rows)["report"] == saved["report"]
    for text, issue in [
        ("101 0 1", "invalid_format"),
        ("nie wiem", "refusal"),
        ("23 1 1", None),
    ]:
        assert live.score(steps[-1], {"text": text})["issue"] == issue


async def test_r7_archive_downloads(api):
    from venom_module_cooperation_lab.language import snapshots

    client, _, _ = api
    data = await client.get("profiles/dataset.json")
    report = await client.get("profiles/report.md")
    bundle = data.json()
    assert report.content == snapshots.markdown(bundle)
    for response in (data, report):
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["content-disposition"].startswith("attachment")
        assert response.headers["x-dataset-sha256"] == bundle["manifest"]["sha256"]
    assert (await client.get("profiles/other")).status_code == 422


async def test_persisted_profiles(api, rig, monkeypatch):
    from venom_module_cooperation_lab.language import profiles, snapshots

    client, _, _ = api
    root = rig[0].store.root / "datasets"
    assert (await client.get("datasets")).json() == {"items": [], "skipped": 0}
    assert not root.exists()
    bundle = snapshots.freeze(dict(profiles=[], skipped=2))
    version = snapshots.save(root, bundle)
    monkeypatch.setattr(profiles, "collect", lambda _: pytest.fail("live read"))
    result = await client.get("datasets")
    assert result.headers["cache-control"] == "no-store"
    (entry,) = result.json()["items"]
    assert entry["downloadable"]
    assert entry["records"] == 0
    assert entry["version"] == version
    base = f"datasets/{version}/"
    assert (await client.get(base + "report.md")).content == snapshots.markdown(bundle)
    assert (await client.get(base + "dataset.json")).json() == bundle
    assert (await client.get("datasets/v1/report.md")).status_code == 422
    assert (await client.get(base + "arbitrary")).status_code == 422
    next(root.glob("*.r7")).write_bytes(b"bad")
    assert (await client.get("datasets")).json() == {"items": [], "skipped": 1}
    assert (await client.get(base + "dataset.json")).status_code == 409


async def test_campaign_budget_and_reuse(api, rig):
    client, service, _ = api
    runner, _ = rig
    factory = runner.adapter_factory

    def answers(*args):
        adapter = factory(*args)
        adapter.responses = ["8workers 2workers 4workers", "8 2 4"] * 4
        return adapter

    runner.adapter_factory = answers
    request = dict(model=SPEC.model_id, goal="formats", budget=9)

    async def preview(**changes):
        result = await client.post("campaigns/plan", json={**request, **changes})
        assert result.status_code == 200, result.text
        return result.json()

    assert (await preview(goal="exchange"))["calls"] == 7
    assert (await preview(goal="laws", budget=34))["calls"] == 34
    assert (await preview(goal="channel", budget=120))["calls"] > 0
    assert (
        await client.post("campaigns/plan", json=dict(request, goal="turing"))
    ).status_code == 404
    assert (
        await client.post("campaigns/plan", json=dict(request, budget=121))
    ).status_code == 422
    small = await preview(budget=7)
    assert small["calls"] == 0
    assert small["minimum"] == 8
    assert small["config"] is None

    async def start(plan, headers=KEY):
        return await client.post(
            "campaigns/start",
            headers=headers,
            json={**plan["request"], "digest": plan["digest"]},
        )

    assert (await start(small)).status_code == 409
    first = await preview()
    assert first["calls"] == 8
    assert first["reused"] == 0
    assert not rig[1]
    result = await start(first)
    assert result.status_code == 202, result.text
    rid = result.json()["id"]
    await service.task
    saved = service.snapshot(rid)
    assert saved["status"] == "completed", saved["error"]
    assert service.store.history()[0]["campaign_goal"] == "formats"
    assert saved["campaign"] == first
    assert saved["campaign_report"]["covered"] == 1
    assert saved["campaign_report"]["groups"]["bench_json"]["count"] == 1
    assert (await start(first)).json()["id"] == rid
    assert (await start(small)).status_code == 409
    assert (await start(first, {"Idempotency-Key": "other"})).status_code == 409
    second = await preview()
    assert second["baseline"] == saved["campaign_report"]
    assert second["reused"] == 8
    assert second["sources"][0]["id"] == rid
    assert second["config"]["cases"] == first["remaining"][:1]
    assert (await preview(budget=120))["remaining"] == []
    saved["digest"] = "changed"
    service.store.save(saved)
    assert (await preview())["reused"] == 0


async def test_campaign_complete_offline(api):
    client, service, _ = api
    request = dict(model=SPEC.model_id, goal="laws", budget=34)
    initial = (await client.post("campaigns/plan", json=request)).json()
    result = await client.post(
        "campaigns/start", json=dict(request, digest=initial["digest"]), headers=KEY
    )
    await service.task
    saved = service.snapshot(result.json()["id"])
    assert saved["campaign_report"]["complete"]
    next_plan = (await client.post("campaigns/plan", json=request)).json()
    assert next_plan["reused"] == 34
    assert not next_plan["calls"]
    assert next_plan["sources"][0]["report"]["laws"] == saved["report"]["laws"]
    assert (
        await client.post(
            "campaigns/start",
            json=dict(request, digest=next_plan["digest"]),
            headers={"Idempotency-Key": "again"},
        )
    ).status_code == 409


@pytest.mark.parametrize("poor", [False, True, None])
async def test_comparison_adaptive(api, rig, monkeypatch, poor):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from venom_module_cooperation_lab.language import remote_api

    client, _, _ = api
    runner, adapters = rig
    factory = runner.adapter_factory
    pairs = [
        ["8workers 2workers 4workers", "8 2 4"],
        ["200ms 50ms 100ms", "200 50 100"],
    ]
    sent = []

    def answers(*args):
        index = len(adapters)
        adapter = factory(*args)
        adapter.responses = pairs[index] * 4
        adapter.responses[0] = "labels: 8workers 2workers 4workers"
        return adapter

    runner.adapter_factory = answers

    async def execute(**kw):
        n = len(sent)
        sent.append(kw["user"])
        if poor is None and n == 0:
            assert (await client.post("openrouter/runs/r9/stop")).status_code == 202
        text = pairs[n // 8][n % 2]
        if poor and n % 2:
            text = "2 8 4"
        return dict(
            receipt_id=kw["request_id"],
            model=kw["model"],
            provider="test",
            confirmed_model=True,
            confirmed_provider=True,
            usage=dict(prompt_tokens=10, completion_tokens=8),
            text="labels: 8workers 2workers 4workers" if n == 0 else text,
            finish_reason="stop",
            cost_usd="0.0005",
        )

    host = SimpleNamespace(
        temporary_routes=lambda models: nullcontext(),
        quote_isolated=lambda **kw: dict(
            provider="test", quote_hash="mock", estimated_usd="0.001"
        ),
        execute_isolated=execute,
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    body = dict(
        local=SPEC.model_id,
        remote="vendor/model",
        calls=32,
        usd="0.02",
        remote_limit=768 if poor is None else 192,
    )

    async def plan(**changes):
        resp = await client.post("comparisons/plan", json={**body, **changes})
        assert resp.status_code == 200, resp.text
        return resp.json()

    if poor is None:
        from venom_module_cooperation_lab.language import comparison, path_budget

        store = runner.store
        step = (await plan())["rounds"][0]["missing"][0]
        ticket = comparison._step(store, step, 192).ticket
        path_budget.reserve(
            store, "openrouter", body["remote"], "B", ticket, 200, "0.001"
        )
        path_budget.settle(store, "openrouter", body["remote"], ticket, 100, "0.0001")
        assert (await plan(remote_limit=192))["reason"] == "receipt_missing"
    assert (await plan(calls=15))["reason"] == "calls"
    assert (await plan(usd="0.007"))["reason"] == "usd"
    assert (await plan(usd="0.008"))["calls"] == 16
    preview = await plan()
    assert preview["calls"] == 32
    assert (
        await client.post("comparisons/start", json=dict(body, digest="0" * 64))
    ).status_code == 409
    assert not sent
    assert not adapters
    if poor is None:
        interrupted = await client.post(
            "comparisons/start", json=dict(body, digest=preview["digest"])
        )
        assert interrupted.status_code == 409
        assert len(sent) == 1
        preview = await plan()
        assert preview["calls"] == 23
    result = await client.post(
        "comparisons/start", json=dict(body, digest=preview["digest"])
    )
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["used"] == (23 if poor is None else 16 if poor else 32)
    assert (await client.get("comparisons")).json() == [data]
    assert len(sent) == (8 if poor else 16)
    assert data["decision"]["recommendation"] == ("stop_quality" if poor else "local")
    monkeypatch.setattr(remote_api, "_host", lambda: pytest.fail("offline"))
    analysis = (await client.get("escalation")).json()
    assert analysis["rows"][0]["kind"] == "format"
    assert analysis["rows"][0]["recovered"] == (0 if poor else 1)
    assert analysis["rows"][0]["errors"] == (1 if poor else 2)
    assert analysis["rows"][0]["per_recovery_usd"] == (None if poor else "0.0010000000")
    assert analysis == (await client.get("escalation")).json()
    assert "labels:" not in str(analysis)
    replay = await plan()
    assert replay["calls"] == 0
    assert replay["decision"] == data["decision"]
    assert (
        await client.post("comparisons/start", json=dict(body, digest=replay["digest"]))
    ).status_code == 409


@pytest.mark.parametrize("backend", ["local", "openrouter"])
async def test_studies(api, rig, monkeypatch, backend):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from venom_module_cooperation_lab.language import remote_api

    client, service, _ = api
    first = service.models()[0]
    second = dict(
        first, artifact="second", model_id="other", digest="other", architecture="other"
    )
    monkeypatch.setattr(service, "models", lambda: [first, second])
    monkeypatch.setattr(
        service.runner, "adapter_factory", lambda model, lease: FakeAdapter(lease)
    )
    sent = []

    async def execute(**kw):
        sent.append(kw["user"])
        return dict(
            receipt_id=kw["request_id"],
            model=kw["model"],
            provider="test",
            confirmed_model=True,
            confirmed_provider=True,
            usage=dict(prompt_tokens=10, completion_tokens=8),
            text="unknown",
            finish_reason="stop",
            cost_usd="0.0005",
        )

    host = SimpleNamespace(
        temporary_routes=lambda models: nullcontext(),
        quote_isolated=lambda **kw: dict(
            provider="test", quote_hash="mock", estimated_usd="0.001"
        ),
        execute_isolated=execute,
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    local = backend == "local"
    body = dict(
        local=SPEC.model_id,
        peer="other" if local else "vendor/model",
        backend=backend,
        goal="channel",
        calls=90,
        usd="0.02",
    )

    async def plan(**changes):
        resp = await client.post("studies/plan", json={**body, **changes})
        assert resp.status_code == 200, resp.text
        return resp.json()

    assert (await plan(calls=1))["reason"] == "calls"
    if local:
        assert (await plan(goal="live"))["calls"] == 64
        assert (await plan(goal="exchange"))["calls"] == 28
        assert (await plan(goal="laws"))["calls"] == 68
    else:
        assert (
            await client.post("studies/plan", json=dict(body, goal="live"))
        ).status_code == 422
    preview = await plan()
    assert preview["calls"] == (90 if local else 49)
    assert (
        await client.post("studies/start", json=dict(body, digest="0" * 64))
    ).status_code == 409
    res = await client.post("studies/start", json=dict(body, digest=preview["digest"]))
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["decision"]["recommendation"] == "descriptive"
    assert data["spent_usd"] == ("0" if local else "0.0020")
    assert len(sent) == (0 if local else 4)
    assert (await client.get("comparisons")).json() == [data]
    monkeypatch.setattr(remote_api, "_host", lambda: pytest.fail("offline"))
    replay = await plan()
    assert replay["calls"] == 0
    assert replay["decision"] == data["decision"]
    assert (
        await client.post("studies/start", json=dict(body, digest=replay["digest"]))
    ).status_code == 409


@pytest.mark.parametrize("fail,hold", [(False, False), (True, False), (False, True)])
async def test_cross_pilot(api, monkeypatch, fail, hold):
    import json
    from contextlib import nullcontext
    from types import SimpleNamespace

    from venom_module_cooperation_lab.language import cross, l2, remote_api

    client, service, _ = api
    rows = cross.fixtures()
    monkeypatch.setattr(cross, "PAUSE", 0)
    answers = [
        "2workers 8workers 4workers",
        "2 8 4",
        "14days 7days 28days",
        "14 7 28",
        *[json.dumps(l2._answer(json.loads(r["rubric"]["key"]))) for r in rows[4:6]],
        "A",
        "B",
    ]
    assert all(
        cross.grade(r, dict(text=a))["passed"]
        for r, a in zip(rows, answers, strict=True)
    )
    sent = []

    async def execute(**kw):
        n = next(i for i, r in enumerate(rows) if r["prompt"] == kw["user"])
        sent.append((kw["model"], n))
        return dict(
            receipt_id=kw["request_id"],
            model=kw["model"],
            provider="test",
            confirmed_model=True,
            confirmed_provider=True,
            usage=dict(prompt_tokens=10, completion_tokens=8),
            text="bad"
            if fail and n in (3, 5, 7) and kw["model"] == cross.MODELS[0]
            else answers[n],
            finish_reason="stop",
            cost_usd="0.00005",
        )

    host = SimpleNamespace(
        temporary_routes=lambda models: nullcontext(),
        quote_isolated=lambda **kw: dict(
            provider="test", quote_hash="mock", estimated_usd="0.0001"
        ),
        execute_isolated=execute,
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    if hold:
        from venom_module_cooperation_lab.language import path_budget

        model = cross.MODELS[0]
        ticket = cross._call(model, rows[1]).ticket
        path_budget.reserve(
            service.store.base, "openrouter", model, "C", ticket, 1500, "0.0001"
        )
        host.verify_isolated_rate_limit = lambda **kw: None
        assert (await client.post("cross/plan")).status_code == 409
        host.verify_isolated_rate_limit = lambda **kw: "0.0001"
    plan = (await client.post("cross/plan")).json()
    assert plan["calls"] == 16 - int(hold)
    assert not sent
    assert (
        await client.post("cross/start", json={"digest": "0" * 64})
    ).status_code == 409
    assert not sent
    res = await client.post("cross/start", json=dict(digest=plan["digest"]))
    assert res.status_code == 200, res.text
    result = res.json()
    assert result["used"] == len(set(sent)) == (16 if fail else 12) - int(hold)
    if hold:
        assert (model, 1) not in sent
        assert result["decision"]["metrics"][0]["first"] is None
        assert result["held_usd"] == "0.0001"
        assert path_budget.reservation(service.store.base, model, ticket) == (
            "rejected",
            "0.0001",
        )
    assert [r["second"] for r in result["decision"]["metrics"]] == [
        1,
        1 if fail else None,
    ] * 3
    assert (await client.get("comparisons")).json() == [result]
    monkeypatch.setattr(remote_api, "_host", lambda: pytest.fail("offline"))
    replay = (await client.post("cross/plan")).json()
    assert replay["calls"] == 0
    assert replay["decision"] == result["decision"]
    assert (
        await client.post("cross/start", json=dict(digest=replay["digest"]))
    ).status_code == 409

    analysis = (await client.get("escalation")).json()
    assert len(analysis["rows"]) == int(hold)
    if hold:
        assert analysis["rows"][0]["kind"] == "technical"
        assert analysis["rows"][0]["recovered"] == 1


async def test_escalation_cascade():
    from venom_module_cooperation_lab.language import escalation as e

    first, second = e.cross.MODELS

    def trial(i, model, limit, kind):
        return dict(
            prompt_digest=str(i),
            local=dict(id=str(i), model="Gemma", limit=192, kind="semantic"),
            target=dict(
                id=model + str(i),
                model=model,
                limit=limit,
                kind=kind,
                cost="0.001" if limit == 192 else "0.004",
            ),
        )

    items = [
        trial(1, first, 192, "pass"),
        trial(1, second, 768, "pass"),
        trial(2, first, 192, "semantic"),
        trial(2, second, 768, "pass"),
        trial(3, first, 192, "format"),
    ]
    pairs = e._pairs(items + items)
    assert len(pairs) == 7
    row = e._cascade(pairs)[0]
    assert row["paired"] == row["recovered"] == 2
    assert row["cost_usd"] == "0.006"
    assert e._kind(dict(passed=False, issue="timeout")) == "technical"
    assert not e._cascade(pairs, format_only=True)
    for p in items:
        p["local"]["kind"] = "format"
    assert e._cascade(pairs, format_only=True)[0]["recovered"] == 1


@pytest.mark.parametrize("fallback", [False, True, "interrupt"])
async def test_validation_pilot(api, rig, monkeypatch, fallback):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from venom_module_cooperation_lab.language import cross, remote_api

    client, _, _ = api
    runner, _ = rig
    factory = runner.adapter_factory
    sent = []
    monkeypatch.setattr(cross, "PAUSE", 0)

    def answers(*args):
        adapter = factory(*args)
        adapter.responses = [
            "index:8 render:2 export_csv:4",
            "4 8 2",
            "200ms 100ms 50ms" if fallback else "50ms 100ms 50ms",
            "50 100 200" if fallback else "50 100 50",
        ]
        return adapter

    runner.adapter_factory = answers

    async def execute(**kw):
        sent.append(kw["model"])
        if fallback == "interrupt" and len(sent) == 1:
            assert (await client.post("openrouter/runs/r13/stop")).status_code == 202
        return dict(
            receipt_id=kw["request_id"],
            model=kw["model"],
            provider="test",
            confirmed_model=True,
            confirmed_provider=True,
            usage=dict(prompt_tokens=10, completion_tokens=8),
            text=["unknown 100ms 50ms", "50ms 100ms 50ms", "50 100 50"][len(sent) - 1],
            finish_reason="stop",
            cost_usd="0.00005",
            elapsed_ms=100,
        )

    host = SimpleNamespace(
        temporary_routes=lambda models: nullcontext(),
        quote_isolated=lambda **kw: dict(
            provider="test", quote_hash="mock", estimated_usd="0.0001"
        ),
        execute_isolated=execute,
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    body = dict(local=SPEC.model_id)
    plan = (await client.post("validation/plan", json=body)).json()
    assert (plan["local_calls"], plan["calls"]) == (4, 6)
    assert (
        await client.post("validation/start", json=dict(body, digest="0" * 64))
    ).status_code == 409
    assert not sent
    response = await client.post(
        "validation/start", json=dict(body, digest=plan["digest"])
    )
    if fallback == "interrupt":
        assert response.status_code >= 400
        assert "campaign_stopped" in response.text
        plan = (await client.post("validation/plan", json=body)).json()
        assert (plan["local_calls"], plan["calls"]) == (0, 5)
        response = await client.post(
            "validation/start", json=dict(body, digest=plan["digest"])
        )
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["final"] == 4, report
    assert report["raw"] == (1 if fallback else 3), report
    assert report["missed"] == report["unnecessary"] == 0
    assert report["repairs"] == 1
    assert sent == ([*cross.MODELS, cross.MODELS[1]] if fallback else [])
    assert report["used"] == len(sent) - int(fallback == "interrupt")
    assert (await client.get("validation")).json() == report
    monkeypatch.setattr(remote_api, "_host", lambda: pytest.fail("replay"))
    assert (await client.post("validation/plan", json=body)).json()["report"] == report


@pytest.mark.parametrize("fallback", [True, False])
async def test_coding_paired_strategies(api, rig, monkeypatch, fallback):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from venom_module_cooperation_lab.language import coding_tasks, remote_api

    client, _, _ = api
    runner, adapters = rig
    factory = runner.adapter_factory
    sent = []

    def answers(*args):
        adapter = factory(*args)
        adapter.responses = [
            "30,2048,1",
            "128 16384 300",
            "min min" if fallback else "max min",
            "and ==",
        ]
        return adapter

    runner.adapter_factory = answers

    async def execute(**kw):
        sent.append(kw["user"])
        return dict(
            receipt_id=kw["request_id"],
            model=kw["model"],
            provider="test",
            confirmed_model=True,
            confirmed_provider=True,
            usage=dict(prompt_tokens=10, completion_tokens=8),
            text="max min",
            finish_reason="stop",
            cost_usd="0.00005",
            elapsed_ms=100,
        )

    host = SimpleNamespace(
        temporary_routes=lambda models: nullcontext(),
        quote_isolated=lambda **kw: dict(
            provider="test", quote_hash="mock", estimated_usd="0.0001"
        ),
        execute_isolated=execute,
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    body = dict(local=SPEC.model_id)
    plan = (await client.post("coding/plan", json=body)).json()
    assert plan.get("calls") == plan.get("local_calls") == 4, plan
    assert not sent
    assert not adapters
    response = await client.post("coding/start", json=dict(body, digest=plan["digest"]))
    assert response.status_code == 200, response.text
    report = response.json()
    assert [s["passed"] for s in report["strategies"]] == [
        3,
        2 - int(fallback),
        3 - int(fallback),
        3,
    ]
    assert [s["calls"] for s in report["strategies"]] == [0, 4, 4, 4 + int(fallback)]
    assert report["missed"] == 1
    assert report["repairs"] == 1
    assert sent == ([coding_tasks.TASKS["poll_clamp"]] if fallback else [])
    assert (await client.get("coding")).json() == report
    assert (await client.get("validation")).json() == {}
    assert (await client.post("coding/plan", json=body)).json()["report"] == report
    assert sum(len(a.recorded) for a in adapters) == 4


@pytest.mark.parametrize("fallback", [False, True])
async def test_routing_boundary_pilot(api, rig, monkeypatch, fallback):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from venom_module_cooperation_lab.language import cross, remote_api, routing_tasks

    client, _, _ = api
    runner, adapters = rig
    factory = runner.adapter_factory
    sent = []
    monkeypatch.setattr(cross, "PAUSE", 0)

    def answers(*args):
        adapter = factory(*args)
        adapter.responses = [
            "1,0,1,0",
            "0 1 120 120" if fallback else "ERR 1 120 120",
            "and ==" if fallback else "and >=",
        ]
        return adapter

    runner.adapter_factory = answers

    async def execute(**kw):
        sent.append((kw["model"], kw["user"]))
        return dict(
            receipt_id=kw["request_id"],
            model=kw["model"],
            provider="test",
            confirmed_model=True,
            confirmed_provider=True,
            usage=dict(prompt_tokens=10, completion_tokens=8),
            text="ERR 1 120 120" if len(sent) == 1 else "and ==",
            finish_reason="stop",
            cost_usd="0.00005",
            elapsed_ms=100,
        )

    host = SimpleNamespace(
        temporary_routes=lambda models: nullcontext(),
        quote_isolated=lambda **kw: dict(
            provider="test", quote_hash="mock", estimated_usd="0.0001"
        ),
        execute_isolated=execute,
    )
    monkeypatch.setattr(remote_api, "_host", lambda: host)
    body = dict(local=SPEC.model_id)
    plan = (await client.post("routing/plan", json=body)).json()
    assert plan.get("calls") == plan.get("local_calls") == 3, plan
    assert not sent
    assert not adapters
    response = await client.post(
        "routing/start", json=dict(body, digest=plan["digest"])
    )
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["algorithm"] == 2
    assert report["local_calls"] == 3
    assert report["final"] == 5 - int(fallback)
    assert report["missed"] == 0
    assert report["repairs"] == 1
    assert report["used"] == 2 * int(fallback)
    assert sent == (
        [
            (cross.MODELS[0], routing_tasks.TASKS["deadline"]),
            (cross.MODELS[1], routing_tasks.TASKS["solver_limit"]),
        ]
        if fallback
        else []
    )
    assert [r["task"] for r in report["rows"]] == list(routing_tasks.TASKS)
    assert (await client.get("routing")).json() == report
    assert (await client.get("coding")).json() == {}
    assert (await client.post("routing/plan", json=body)).json()["report"] == report
    assert sum(len(a.recorded) for a in adapters) == 3


@pytest.mark.parametrize(
    "flags,guard,final,missed,rejected",
    [
        ("101001", "or >=", 5, 0, 0),
        ("100001", "or ==", 3, 1, 1),
    ],
)
async def test_direct_local_audit(
    api, rig, monkeypatch, flags, guard, final, missed, rejected
):
    from venom_module_cooperation_lab.language import direct_tasks, remote_api

    client, _, _ = api
    runner, adapters = rig
    factory = runner.adapter_factory

    def answers(*args):
        adapter = factory(*args)
        adapter.responses = [flags, "or >", guard]
        return adapter

    runner.adapter_factory = answers
    monkeypatch.setattr(remote_api, "_host", lambda: pytest.fail("Remote access"))
    body = dict(local=SPEC.model_id)
    plan = (await client.post("direct/plan", json=body)).json()
    assert plan["local_calls"] == 3
    assert plan["calls"] == 0
    assert not adapters
    stale = await client.post("direct/start", json=dict(body, digest="0" * 64))
    assert stale.is_error
    assert not adapters
    response = await client.post("direct/start", json=dict(body, digest=plan["digest"]))
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["algorithm"] == 2
    assert report["local_calls"] == 3
    assert report["used"] == report["escalations"] == 0
    assert report["final"] == final
    assert report["missed"] == missed
    assert report["rejected"] == rejected
    assert report["repairs"] == 1 - missed
    assert [r["task"] for r in report["rows"]] == list(direct_tasks.TASKS)
    assert [r["validation"] for r in report["rows"]] == ["full"] * 2 + ["partial"] * 3
    assert (await client.get("direct")).json() == report
    assert (await client.get("routing")).json() == {}
    replay = (await client.post("direct/plan", json=body)).json()
    assert replay["report"] == report
    assert replay["local_calls"] == 0
    assert sum(len(a.recorded) for a in adapters) == 3


@pytest.mark.parametrize(
    "answer,final,missed,rejected",
    [("and >", 5, 0, 0), ("and >=", 4, 1, 0), ("and <=", 4, 0, 1)],
)
async def test_search_pilot(api, rig, monkeypatch, answer, final, missed, rejected):
    from venom_module_cooperation_lab.language import remote_api

    client, _, _ = api
    runner, adapters = rig
    factory = runner.adapter_factory

    def answers(*args):
        adapter = factory(*args)
        adapter.responses = [answer]
        return adapter

    runner.adapter_factory = answers
    monkeypatch.setattr(remote_api, "_host", lambda: pytest.fail("remote access"))
    body = dict(local=SPEC.model_id)
    plan = (await client.post("search/plan", json=body)).json()
    assert plan["local_calls"] == 1
    assert plan["calls"] == 0
    assert not adapters
    response = await client.post("search/start", json=dict(body, digest=plan["digest"]))
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["extra_probes"] == 3
    assert report["algorithm"] == 4
    assert report["final"] == final
    assert report["missed"] == missed
    assert report["rejected"] == rejected
    assert report["rows"][-1]["search"]["remaining"] == 5
    assert (await client.get("search")).json() == report
    assert (await client.get("direct")).json() == {}
    replay = (await client.post("search/plan", json=body)).json()
    assert replay["report"] == report
    assert replay["local_calls"] == 0
    assert sum(len(a.recorded) for a in adapters) == 1


@pytest.mark.parametrize(
    "answer,final,rejected", [("or >", 5, 0), ("?", 4, 1), ("or !=", 4, 0)]
)
async def test_probe_paired_pilot(api, rig, monkeypatch, answer, final, rejected):
    from venom_module_cooperation_lab.language import remote_api

    client, _, _ = api
    runner, adapters = rig
    factory = runner.adapter_factory

    def answers(*args):
        adapter = factory(*args)
        adapter.responses = [answer, "or >", "or !="]
        return adapter

    runner.adapter_factory = answers
    monkeypatch.setattr(remote_api, "_host", lambda: pytest.fail("remote access"))
    body = dict(local=SPEC.model_id)
    plan = (await client.post("probe/plan", json=body)).json()
    assert plan["local_calls"] == 3
    assert plan["calls"] == 0
    assert not adapters
    stale = await client.post("probe/start", json=dict(body, digest="0" * 64))
    assert stale.is_error
    assert not adapters
    response = await client.post("probe/start", json=dict(body, digest=plan["digest"]))
    assert response.status_code == 200, response.text
    report = response.json()
    first, second = report["arms"]
    assert report["used"] == report["escalations"] == 0
    assert first["local_calls"] == report["local_calls"] == 3
    assert first["final"] == report["final"] == final
    assert first["rejected"] == rejected
    assert first["missed"] == report["missed"] == int(answer == "or !=")
    assert second["final"] == 5
    assert second["local_calls"] == 2
    assert second["algorithm"] == 3
    assert second["missed"] == 0
    assert second["extra_probes"] > first["extra_probes"]
    pairs = {r["task"]: r["comparison"] for r in report["rows"]}
    assert [r["local"] for r in pairs["message_size"]] == [True, False]
    assert all(r["remaining"] == 0 for r in pairs["token_length"])
    assert (await client.get("probe")).json() == report
    assert (await client.get("search")).json() == {}
    replay = (await client.post("probe/plan", json=body)).json()
    assert replay["report"] == report
    assert replay["local_calls"] == 0
    assert sum(len(a.recorded) for a in adapters) == 3


@pytest.mark.parametrize(
    "outputs,ops,ids",
    [
        (["or >", "I", "A", "and <"], (2, 2), (2, 2)),
        (["I", "or >", "L", "or >"], (1, 0), (1, 0)),
    ],
)
async def test_pool_paired_pilot(api, rig, monkeypatch, outputs, ops, ids):
    from venom_module_cooperation_lab.language import pool_formats, remote_api

    client, _, _ = api
    runner, adapters = rig
    factory = runner.adapter_factory

    def answers(*args):
        adapter = factory(*args)
        adapter.responses = outputs.copy()
        return adapter

    runner.adapter_factory = answers
    monkeypatch.setattr(remote_api, "_host", lambda: pytest.fail("remote access"))
    body = dict(local=SPEC.model_id)
    plan = (await client.post("pool/plan", json=body)).json()
    assert plan["local_calls"] == 4
    assert plan["calls"] == 0
    assert not adapters
    stale = await client.post("pool/start", json=dict(body, digest="0" * 64))
    assert stale.is_error
    assert not adapters
    response = await client.post("pool/start", json=dict(body, digest=plan["digest"]))
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["used"] == 0
    assert report["local_calls"] == 4
    assert report["algorithm"] == 3
    assert len(report["rows"]) == 5
    base, empty, checked = report["pools"]
    assert base["wrong"] == empty["wrong"] == 1
    assert empty["correct"] > base["correct"]
    assert checked["wrong"] == 0
    assert checked["correct"] == 3
    for fmt, expected in zip(report["formats"], (ops, ids), strict=True):
        assert expected == (fmt["valid"], fmt["passed"])
        assert fmt["calls"] == 2
        assert fmt["final"] == 3 + expected[1]
        assert fmt["input_tokens"] == 40
        assert fmt["output_tokens"] == 16
    assert report["codes"] == pool_formats.CODES
    assert (await client.get("pool")).json() == report
    assert (await client.get("probe")).json() == {}
    replay = (await client.post("pool/plan", json=body)).json()
    assert replay["report"] == report
    assert replay["local_calls"] == 0
    assert sum(len(a.recorded) for a in adapters) == 4

    assert (await client.delete("runs/" + report["source"])).is_success
    replacement = (await client.post("pool/plan", json=body)).json()
    assert replacement["local_calls"] == 4
    assert replacement["digest"] != plan["digest"]
    fresh = await client.post(
        "pool/start", json=dict(body, digest=replacement["digest"])
    )
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["source"] != report["source"]
    assert (await client.post("order/plan", json=body)).json()["baseline"][
        "source"
    ] == fresh.json()["source"]


def test_pool_formats_are_disjoint():
    from venom_module_cooperation_lab.language import pool_formats as formats

    for code, pair in formats.CODES.items():
        assert (
            formats.decode("id", " " + code + "\n")
            == formats.decode("ops", pair)
            == pair
        )
        assert formats.decode("id", pair) is formats.decode("ops", code) is None
    for invalid in ("", "Z", "A or B", "A" * 129):
        assert formats.decode("id", invalid) is None
    assert formats.validate("board_size_id", "A") is None
    for key in ("model_name", "judge_score"):
        ops, ids = (formats.TASKS[f"{key}_{fmt}"] for fmt in formats.FORMATS)
        assert ops.split("Return only")[0] == ids.split("Return only")[0]


def test_order_independent_changes(monkeypatch):
    from venom_module_cooperation_lab.language import order_tasks as order
    from venom_module_cooperation_lab.language import pool_formats

    original, position, label = order.MENUS.values()
    assert list(position.items()) == list(reversed(original.items()))
    assert list(label.values()) == list(original.values())
    assert all(label[k] != v for k, v in original.items())
    assert list(order.TASKS) == [
        "model_name_position",
        "model_name_label",
        "judge_score_label",
        "judge_score_position",
    ]
    for task in order.CASES:
        assert order._prompt(task, "original") == pool_formats.TASKS[task + "_id"]
    assert order.validate("model_name_label", " C ") == "C"
    assert order.validate("model_name_label", "A") is None
    assert not order.passed("judge_score_position", "A" * 129)
    monkeypatch.setitem(pool_formats.TASKS, "model_name_id", "missing menu")
    with pytest.raises(ValueError, match="invalid_pool_menu"):
        order._prompt("model_name", "label")


@pytest.mark.parametrize(
    "outputs,passes,first,letters,same",
    [
        (["I", "C", "G", "A"], [1, 2, 2], [2, 0, 1], [2, 1, 0], [2, 1, 1]),
        (["L", "G", "G", "L"], [1, 0, 1], [2, 2, 2], [2, 0, 0], [2, 0, 2]),
        (["A", "A", "A", "A"], [1, 1, 0], [2, 0, 0], [2, 2, 2], [2, 2, 0]),
        (["?", "?", "?", "?"], [1, 0, 0], [2, 0, 0], [2, 0, 0], [2, 0, 0]),
    ],
)
async def test_order_reuses_pool(
    api, rig, monkeypatch, outputs, passes, first, letters, same
):
    from venom_module_cooperation_lab.language import remote_api

    client, _, _ = api
    runner, adapters = rig
    factory = runner.adapter_factory

    def answers(*args):
        adapter = factory(*args)
        adapter.responses = (
            ["and and", "A", "A", "A <"] if len(adapters) == 1 else outputs.copy()
        )
        return adapter

    runner.adapter_factory = answers
    monkeypatch.setattr(remote_api, "_host", lambda: pytest.fail("remote access"))
    body = dict(local=SPEC.model_id)
    missing = await client.post("order/plan", json=body)
    assert missing.status_code == 409
    assert not adapters
    pool = (await client.post("pool/plan", json=body)).json()
    prior = (
        await client.post("pool/start", json=dict(body, digest=pool["digest"]))
    ).json()
    preview = await client.post("order/plan", json=body)
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    assert plan["baseline"]["source"] == prior["source"]
    assert plan["calls"] == 0
    assert plan["local_calls"] == 4
    stale = await client.post("order/start", json=dict(body, digest=pool["digest"]))
    assert stale.is_error
    assert len(adapters) == 1
    response = await client.post("order/start", json=dict(body, digest=plan["digest"]))
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["reused"] == 2
    assert report["local_calls"] == 4
    assert not report["used"]
    for field, values in (
        ("passed", passes),
        ("first", first),
        ("letter_a", letters),
        ("same_pair", same),
        ("always_a", [1, 1, 0]),
        ("always_first", [1, 0, 1]),
    ):
        assert [c[field] for c in report["conditions"]] == values
    assert (await client.get("order")).json() == report
    assert (await client.get("pool")).json() == prior
    replay = (await client.post("order/plan", json=body)).json()
    assert replay["report"] == report
    assert replay["local_calls"] == 0
    assert [len(a.recorded) for a in adapters] == [4, 4]


async def test_boundary_archive_read_only(api, monkeypatch):
    from venom_module_cooperation_lab.language import (
        boundary_audit as audit,
    )
    from venom_module_cooperation_lab.language import (
        comparison,
    )

    client, _, _ = api
    assert (await client.get("boundary")).json() == {}
    history = []
    for i, version in enumerate(audit.VERSIONS):
        rows = []
        for key in audit.KEYS[i]:
            row = dict(task=key, passed=False)
            if i == 3:
                row["search"] = audit.search_tasks.trace(key)
            if i == 4:
                row["comparison"] = [
                    dict(trace=audit.probe_tasks.trace(key, 2), passed=False)
                ]
            if i == 5:
                row["policies"] = [dict(audit.pool_tasks.trace(key), passed=None)]
                row["answers"] = [dict(format="id", passed=False)]
            if i == 6:
                row["answers"] = [dict(variant="original", passed=False)]
            rows.append(row)
        history.append(
            dict(
                version=version,
                local="a",
                local_name="Example",
                source=str(i),
                approval=str(i),
                local_digest="test",
                rows=rows,
                baseline=dict(source="5", approval="5"),
            )
        )
    monkeypatch.setattr(
        comparison, "history", lambda store, *, retained: history if retained else []
    )
    response = await client.get("boundary")
    assert response.headers["cache-control"] == "no-store"
    report = response.json()
    assert len(report["rows"]) == 18
    assert [a["correct"] for a in report["arms"]] == [
        7,
        10,
        12,
        11,
        12,
        14,
        15,
        15,
        18,
        12,
        15,
        12,
        14,
    ]
    assert all(not a["wrong"] for a in report["arms"])
    assert report["arms"][8]["probes"] == 26
    assert (await client.get("boundary")).json() == report
    for target, key, value in [
        (history[0], "local", "b"),
        (history[0], "rows", []),
        (history[0]["rows"][0], "passed", None),
        (history[3]["rows"][0], "search", {}),
        (history[6]["baseline"], "approval", "changed"),
        (history[6]["rows"][0]["answers"][0], "passed", True),
        (history[5]["rows"][0]["policies"][0], "seed", []),
        (history[5]["rows"][0]["policies"][0], "expanded", False),
    ]:
        old = target[key]
        target[key] = value
        assert audit.audit(history) == {}
        target[key] = old
