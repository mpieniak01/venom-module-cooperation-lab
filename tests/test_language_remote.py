"""Remote W1 with an injected, offline execution host."""

import hashlib
import json

import pytest

from venom_module_cooperation_lab.language.manifest import manifest
from venom_module_cooperation_lab.language.references import reference
from venom_module_cooperation_lab.language.remote import (
    RemoteError,
    plan_campaign,
    report_campaign,
    run_campaign,
)

MODELS = ["a/one", "b/two"]


def quote(**request):
    assert set(request) == {"model", "user", "temperature", "max_tokens"}
    assert request["temperature"] == 0
    assert request["max_tokens"] == 192
    return dict(provider="vendor", estimated_usd="0.01", quote_hash="policy1")


@pytest.fixture
def config(tmp_path):
    plan = plan_campaign(models=MODELS, quote=quote)
    answers = {}
    for entry in manifest():
        case, _ = reference(entry["case"], entry["variant"])
        answers[entry["user"]] = " ".join(
            c.solution if entry["role"] == "B2" else c.meaning for c in case.criteria
        )
    calls = []

    async def execute(**req):
        calls.append(req)
        assert req["quote_hash"] == "policy1"
        return dict(
            text=answers[req["user"]],
            model=req["model"],
            provider="vendor",
            receipt_id=req["request_id"],
            elapsed_ms=1,
            usage=dict(prompt_tokens=30, completion_tokens=5),
            finish_reason=None,
            cost_usd="0.001",
        )

    return dict(
        directory=tmp_path,
        campaign_id="test",
        models=MODELS,
        quote=quote,
        execute=execute,
        approved_hash=plan["plan_hash"],
        max_usd="1.92",
        max_requests=192,
    ), calls


def test_manifest():
    data = json.dumps(manifest(), ensure_ascii=False, indent=2) + "\n"
    assert hashlib.sha256(data.encode()).hexdigest() == (
        "9f1c179f358f5c752a13ddfef48992538071c7caaa5fe87f984a7e8b842805f0"
    )
    for independent, n in [(False, 192), (True, 216)]:
        plan = plan_campaign(models=MODELS, quote=quote, independent=independent)
        assert plan["requests"] == n
        assert plan["pilot_requests"] == 2
        assert plan["pilot_estimated_usd"] == "0.02"
        assert sum(len(row["experiments"]) for row in plan["rows"]) == 216
        assert all("user" not in row for row in plan["rows"])


async def test_resume(config, tmp_path):
    opts, calls = config
    with pytest.raises(RemoteError, match="pilot_required"):
        await run_campaign(**opts, stage="full")
    partial = await run_campaign(**opts, stop=lambda: bool(calls))
    assert partial["status"] == "stopped"
    with pytest.raises(RemoteError, match="pilot_required"):
        await run_campaign(**opts, stage="full")
    pilot = await run_campaign(**{**opts, "max_usd": "0.02", "max_requests": 2})
    assert pilot["status"] == "pilot_complete"
    assert pilot["by_role"]["B2"]["passed"] == 2
    assert len(calls) == 2
    report = await run_campaign(**opts, stage="full")
    assert report["status"] == "completed"
    assert (
        len({c["request_id"] for c in calls}) == len(calls) == report["passed"] == 192
    )
    assert report["cost_usd"] == "0.192"
    assert sum(x["passed"] for x in report["by_variant"]) == 216
    assert all("text" not in row for row in report["rows"])
    assert report_campaign(directory=tmp_path, campaign_id="test") == report
    assert await run_campaign(**opts, stage="full") == report
    assert len(calls) == 192
    changed = plan_campaign(models=MODELS, quote=quote, independent=True)
    with pytest.raises(RemoteError, match="campaign_plan_changed"):
        await run_campaign(
            **{**opts, "approved_hash": changed["plan_hash"]}, independent=True
        )


@pytest.mark.parametrize(
    "changes,code",
    [
        ({"max_requests": 1}, "request_limit"),
        ({"max_usd": "0.019"}, "usd_limit"),
        ({"max_usd": "NaN"}, "invalid_usd"),
        ({"max_usd": "abc"}, "invalid_usd"),
        ({"campaign_id": "../escape"}, "invalid_campaign_id"),
        ({"approved_hash": "stale"}, "campaign_not_approved"),
        (
            {"quote": lambda **k: {**quote(**k), "quote_hash": "new"}},
            "campaign_not_approved",
        ),
    ],
)
async def test_refused(config, changes, code):
    opts, calls = config
    with pytest.raises(RemoteError, match=code):
        await run_campaign(**{**opts, **changes})
    assert not calls


@pytest.mark.parametrize("fault", ["timeout", "route", "price", "429"])
async def test_uncertain(config, tmp_path, fault):
    opts, calls = config

    async def broken(**kwargs):
        with pytest.raises(RemoteError, match="unresolved_request"):
            await run_campaign(**opts)
        result = await opts["execute"](**kwargs)
        if fault == "429":

            class RateLimit(RemoteError):
                detail = "openrouter_http_429"

            raise RateLimit("limited")
        if fault == "timeout":
            raise TimeoutError
        return {
            **result,
            **({"provider": "other"} if fault == "route" else {"cost_usd": "0.02"}),
        }

    with pytest.raises((TimeoutError, RemoteError)):
        await run_campaign(**{**opts, "execute": broken})
    report = report_campaign(directory=tmp_path, campaign_id="test")
    if fault == "price":
        assert report["issue"] == "estimate_exceeded"
        assert report["status"] == "blocked"
        assert report["cost_usd"] == "0.02"
        with pytest.raises(RemoteError, match="estimate_exceeded"):
            await run_campaign(**opts)
        assert len(calls) == 1
        return
    assert report["status"] == "pending"
    if fault == "429":
        assert report["issue"] == "openrouter_http_429"
    assert report["pending_request_id"] == calls[0]["request_id"]
    with pytest.raises(RemoteError, match="unresolved_request"):
        await run_campaign(**opts)
    assert len(calls) == 1


async def test_before_send(config, tmp_path):
    opts, calls = config

    class Denied(Exception):
        openrouter_not_sent = True

    async def deny(**req):
        raise Denied

    with pytest.raises(Denied):
        await run_campaign(**{**opts, "execute": deny})
    assert not calls
    assert (await run_campaign(**opts))["status"] == "pilot_complete"
    (tmp_path / "alias").symlink_to(tmp_path / "test")
    with pytest.raises(RemoteError, match="invalid_campaign_directory"):
        report_campaign(directory=tmp_path, campaign_id="alias")


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
async def test_reject_receipt_sidecar_links(config, tmp_path, suffix):
    opts, calls = config
    folder = tmp_path / "test"
    folder.mkdir()
    (folder / ("receipts.sqlite" + suffix)).symlink_to(tmp_path / "unrelated")
    with pytest.raises(RemoteError, match="invalid_campaign_directory"):
        await run_campaign(**opts)
    assert not calls
    assert not (folder / "receipts.sqlite").exists()


def test_invalid_plan_and_missing_report(tmp_path):
    with pytest.raises(RemoteError, match="invalid_models"):
        plan_campaign(models=["x", "x"], quote=quote)
    with pytest.raises(RemoteError, match="unstable_route"):
        plan_campaign(models=["x"], quote=lambda **kw: dict(provider=""))
    for empty in (False, True):
        if empty:
            (tmp_path / "test").mkdir()
            (tmp_path / "test" / "receipts.sqlite").touch()
        with pytest.raises(RemoteError, match="campaign_not_found"):
            report_campaign(directory=tmp_path, campaign_id="test")


async def test_empty_database_and_stale_runner(config, tmp_path):
    import sqlite3
    from contextlib import closing

    from venom_module_cooperation_lab.language.remote import _reserve

    opts, calls = config
    folder = tmp_path / "test"
    folder.mkdir()
    path = folder / "receipts.sqlite"
    path.touch()
    with pytest.raises(RemoteError, match="pilot_required"):
        await run_campaign(**opts, stage="full")
    assert not calls
    pilot = await run_campaign(**opts)
    with (
        closing(sqlite3.connect(path)) as db,
        pytest.raises(RemoteError, match="concurrent_or_pending"),
    ):
        _reserve(db, pilot["rows"][0]["key"])


@pytest.mark.parametrize(
    "change,issue",
    [
        ({"finish_reason": "length"}, "token_limit"),
        ({"finish_reason": "content_filter"}, "incomplete_generation"),
        ({"usage": {"completion_tokens": 192, "prompt_tokens": 12}}, "token_limit"),
        ({"usage": {}}, "missing_usage"),
        ({"text": "  "}, "empty_response"),
        ({"text": "8 2"}, "invalid_response_format"),
    ],
)
async def test_invalid_receipt_stops_before_next_request(config, change, issue):
    opts, calls = config

    async def broken(**kwargs):
        return {**await opts["execute"](**kwargs), **change}

    result = await run_campaign(**{**opts, "execute": broken})
    assert result["status"] == "blocked"
    assert result["issue"] == issue
    assert result["passed"] == 0
    assert result["cost_usd"] == "0.001"
    for stage in ("pilot", "full"):
        with pytest.raises(RemoteError, match=issue):
            await run_campaign(**opts, stage=stage)
    assert len(calls) == 1


def test_unverified_manifest_rejected_before_quote(monkeypatch):
    from venom_module_cooperation_lab.language import remote

    entries = manifest()
    entries[0]["user"] = ""
    monkeypatch.setattr(remote, "manifest", lambda: entries)
    with pytest.raises(RemoteError, match="unverified_manifest"):
        plan_campaign(models=MODELS, quote=lambda **kw: pytest.fail("unexpected quote"))


async def test_long_inputs_first_and_stop_in_full(config):
    opts, calls = config
    await run_campaign(**opts)

    async def execute(**kwargs):
        result = await opts["execute"](**kwargs)
        return {**result, "text": ""} if len(calls) == 6 else result

    report = await run_campaign(**{**opts, "execute": execute}, stage="full")
    assert report["status"] == "blocked"
    assert len(calls) == 6
    assert [(r["role"], r["model"]) for r in report["rows"][2:]] == [
        (role, model) for role in ("B1", "B2") for model in MODELS
    ]
    for row, call in zip(report["rows"][2:], calls[2:], strict=True):
        assert len(call["user"].encode()) == max(
            len(e["user"].encode()) for e in manifest() if e["role"] == row["role"]
        )


async def test_valid_but_wrong_answers_are_observations(config):
    opts, calls = config

    async def wrong(**kwargs):
        return {**await opts["execute"](**kwargs), "text": "2 2 2"}

    report = await run_campaign(**{**opts, "execute": wrong})
    assert report["status"] == "pilot_complete"
    assert len(calls) == 2
    assert report["passed"] == 0
    assert report["issue"] is None


async def test_reduced_exact_subset_and_pilot_reuse(config):
    from venom_module_cooperation_lab.language.remote_api import Approval, Preview

    opts, calls = config
    preview = Preview(models=MODELS, reduced=True)
    plan = plan_campaign(quote=quote, **preview.model_dump())
    assert plan["reduced"]
    assert plan["requests"] == 48
    assert plan["pilot_requests"] == 2
    assert plan["estimated_usd"] == "0.48"
    expected = {
        (model, "paired_" + family + "_a", role, "bench_" + fmt)
        for model in MODELS
        for family in ("pools", "latency", "retention")
        for role in ("B1", "B2")
        for fmt in ("json", "toon", "tron", "en", "map")
        if role == "B2" or fmt not in ("en", "map")
    }
    assert {
        (r["model"], r["case"], r["role"], r["variant"]) for r in plan["rows"]
    } == expected
    assert [r["key"] for r in plan["rows"][:2]] == [
        r["key"] for r in plan_campaign(models=MODELS, quote=quote)["rows"][:2]
    ]
    assert all(r["case"] == "paired_retention_a" for r in plan["rows"][2:6])
    with pytest.raises(RemoteError, match="campaign_not_approved"):
        await run_campaign(**opts, reduced=True)
    assert not calls
    body = Approval(
        **preview.model_dump(),
        stage="pilot",
        max_requests=2,
        max_usd="0.02",
        approved_hash=plan["plan_hash"],
    )
    pilot = await run_campaign(**{**opts, **body.model_dump()})
    assert pilot["status"] == "pilot_complete"
    assert len(calls) == 2
    full = {
        **opts,
        **body.model_dump(),
        "stage": "full",
        "max_requests": 48,
        "max_usd": "0.48",
    }
    report = await run_campaign(**full)
    assert report["status"] == "completed"
    assert report["passed"] == 48
    assert report["by_role"]["B2"]["requests"] == 30
    assert report["by_role"]["B1"]["requests"] == 18
    assert await run_campaign(**full) == report
    assert len(calls) == len({r["request_id"] for r in calls}) == 48


async def test_format_control(config):
    options, calls = config
    options.update(models=MODELS[:1], max_requests=1)
    original = next(
        e["user"]
        for e in manifest()
        if e["case"] == "paired_pools_b"
        and e["role"] == "B1"
        and e["variant"] == "bench_tron"
    )
    execute = options["execute"]

    async def reply(**request):
        sent.append(request["user"])
        return await execute(**{**request, "user": original})

    sent = []
    options["execute"] = reply
    for arm in ("plain", "example"):
        plan = plan_campaign(models=options["models"], quote=quote, b1_control=arm)
        assert plan["requests"] == plan["pilot_requests"] == 1
        options.update(b1_control=arm, approved_hash=plan["plan_hash"], campaign_id=arm)
        result = await run_campaign(**options)
        assert result["rows"][0]["passed"]
        assert result["rows"][0]["experiments"] == ["control_" + arm]
    assert sent[0] == original
    assert "red blue green" in sent[1]
    assert sent[0].split("Message:")[1] == sent[1].split("Message:")[1]
    with pytest.raises(RemoteError, match="invalid_control_mode"):
        plan_campaign(models=MODELS, quote=quote, reduced=True, b1_control="example")


def test_control_fields_separate_from_pilot():
    from venom_module_cooperation_lab.language.hypotheses import remote_rows
    from venom_module_cooperation_lab.language.remote import _score

    plan = plan_campaign(models=MODELS[:1], quote=quote, b1_control="example")
    row = _score(
        plan["rows"][0],
        dict(
            text="2workers 8workers 4workers",
            finish_reason="stop",
            usage=dict(prompt_tokens=346, completion_tokens=12),
            cost_usd="0.00001826",
        ),
    )
    [trial] = remote_rows({"rows": [row]}, set())
    assert trial["control"] == "control_example"
    assert not trial["passed"]
    assert not trial["values"]
    assert trial["checks"] == dict(
        format=True, export_csv=False, index=True, render=False
    )


@pytest.mark.parametrize("fmt", ["json", "tron"])
def test_w1_same_order_map(fmt):
    from venom_module_cooperation_lab.language.remote import control_entry
    from venom_module_cooperation_lab.language.sender import decode

    plain = "plain" if fmt == "tron" else "json_plain"
    a, b = [
        control_entry(manifest(), mode)["user"].split("Message:\n")
        for mode in (plain, fmt + "_aligned")
    ]
    assert a[0] == b[0]
    left, right = decode(fmt, a[1]), decode(fmt, b[1])
    assert left[0]["key"] == "render"
    assert right[0]["key"] == "export_csv"
    left[0], left[4] = left[4], left[0]
    assert left == right


@pytest.mark.parametrize(
    ("fmt", "answer"),
    [
        (
            "tron",
            'class A: key,value\n\n{"rows":[A("zone","eu,west"),'
            'A("retry",4),A("enabled",true)]}',
        ),
        ("toon", 'rows[3]{key,value}:\n  zone,"eu,west"\n  retry,4\n  enabled,true'),
        (
            "json",
            '{"rows":[{"key":"zone","value":"eu,west"},{"key":"retry","value":4},{"key":"enabled","value":true}]}',
        ),
    ],
)
async def test_sender_record(config, fmt, answer):
    from venom_module_cooperation_lab.language.hypotheses import remote_rows
    from venom_module_cooperation_lab.language.sender import grade

    options, _ = config
    options.update(models=MODELS[:1], sender_probe="queue_" + fmt, max_requests=1)
    plan = plan_campaign(models=MODELS[:1], quote=quote, sender_probe="queue_" + fmt)
    options["approved_hash"] = plan["plan_hash"]

    async def reply(**request):
        assert answer not in request["user"]
        return dict(
            text=answer,
            model=request["model"],
            provider="vendor",
            receipt_id=request["request_id"],
            elapsed_ms=1,
            usage=dict(prompt_tokens=30, completion_tokens=30),
            finish_reason="stop",
            cost_usd="0.001",
        )

    options["execute"] = reply
    result = await run_campaign(**options)
    assert set(result["by_role"]) == {"A"}
    if fmt == "toon":
        assert all(
            grade("queue", "bench_toon", answer.replace("zone,", '"zone",')).values()
        )
    assert result["rows"][0]["passed"]
    evidence = report_campaign(
        directory=options["directory"], campaign_id="test", evidence=True
    )
    assert remote_rows(evidence, set())[0]["text"] == answer
    for bad in [
        answer.replace("true", "1"),
        answer + " extra",
        answer.replace("zone", "retry"),
    ]:
        assert not all(grade("queue", "bench_" + fmt, bad).values())
    with pytest.raises(RemoteError):
        plan_campaign(
            models=MODELS, quote=quote, sender_probe="queue_" + fmt, reduced=True
        )


def test_sender_diagnostics_preserve_failure():
    from venom_module_cooperation_lab.language.sender import MAPS, diagnostic, grade

    data = json.dumps(
        {"rows": [dict(key=k, value=v) for k, v in MAPS["cache"].items()]}
    )
    fenced = "`" * 3 + "json\n" + data + "\n" + "`" * 3
    assert diagnostic("cache", "bench_json", fenced) == "markdown_json"
    assert diagnostic("cache", "bench_tron", data) == "plain_json"
    assert diagnostic("queue", "bench_tron", data) is None
    assert not grade("cache", "bench_json", fenced)["format"]
    assert not grade("cache", "bench_tron", data)["format"]


@pytest.mark.parametrize(
    ("bad", "count", "status"),
    [
        ({14}, 24, "completed"),
        ({1}, 1, "blocked"),
        ({14, 15}, 15, "blocked"),
        ({14, 16}, 24, "completed"),
    ],
)
async def test_reduced_operator_format_policy(config, bad, count, status):
    opts, calls = config
    execute = opts["execute"]
    plan = plan_campaign(models=MODELS[:1], reduced=True, quote=quote)

    async def simulate(**kwargs):
        result = await execute(**kwargs)
        if len(calls) in bad:
            result["text"] = "search: 200ms inbox: 50ms login: 100ms"
        return result

    opts.update(
        models=MODELS[:1],
        reduced=True,
        approved_hash=plan["plan_hash"],
        execute=simulate,
        max_requests=24,
        max_usd="0.24",
        approve_series=True,
    )
    report = await run_campaign(**opts)
    if report["status"] == "pilot_complete":
        report = await run_campaign(**opts, stage="full")
    assert report["status"] == status
    assert report["passed"] == count - len(bad)
    assert report["format_errors"] == len(bad)
    assert report["rows"][min(bad) - 1]["issue"] == "invalid_response_format"
    assert report["issue"] == (
        "invalid_response_format" if status == "blocked" else None
    )
    if status == "completed":
        assert await run_campaign(**opts, stage="full") == report
    assert len(calls) == len({c["request_id"] for c in calls}) == count


@pytest.mark.parametrize("versioned", [False, True])
async def test_resume_legacy_reduced_with_new_approval(config, versioned):
    import sqlite3
    from contextlib import closing

    opts, calls = config
    plan = plan_campaign(models=MODELS[:1], reduced=True, quote=quote)
    opts.update(
        models=MODELS[:1],
        reduced=True,
        approved_hash=plan["plan_hash"],
        max_requests=24,
        max_usd="0.24",
    )
    await run_campaign(**opts)
    legacy = dict(plan)
    del legacy["format_policy"], legacy["plan_hash"], legacy["research"]
    if not versioned:
        del legacy["versions"]
    legacy["plan_hash"] = hashlib.sha256(
        json.dumps(legacy, sort_keys=True).encode()
    ).hexdigest()
    path = opts["directory"] / "test" / "receipts.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE plan SET data=?", (json.dumps(legacy),))
        if not versioned:
            db.execute("DROP TABLE instructions")
            db.execute(
                "UPDATE calls SET result=json_remove(result, '$.original') "
                "WHERE result IS NOT NULL"
            )
    with pytest.raises(RemoteError, match="campaign_plan_changed"):
        await run_campaign(**opts)
    with pytest.raises(RemoteError, match="campaign_not_approved"):
        await run_campaign(
            **{**opts, "approved_hash": legacy["plan_hash"]}, stage="full"
        )
    assert len(calls) == 1
    from venom_module_cooperation_lab.language.remote import resume_quote

    with pytest.raises(RemoteError, match="campaign_not_approved"):
        await run_campaign(**opts, stage="full")
    opts["approved_hash"] = resume_quote(opts["directory"], "test", plan, None)[
        "plan_hash"
    ]
    result = await run_campaign(**opts, stage="full")
    assert result["status"] == "completed"
    assert len(calls) == len({r["request_id"] for r in calls}) == 24
    assert "research" not in result
    assert "outcome" not in result
    assert ("versions" in result) is versioned
    with closing(sqlite3.connect(path)) as db:
        assert (
            json.loads(db.execute("SELECT data FROM prior_plan").fetchone()[0])
            == legacy
        )


async def test_explicit_rate_limit_replacement(config):
    from venom_module_cooperation_lab.language.remote import resume_quote

    opts, calls = config
    plan = plan_campaign(models=MODELS[:1], reduced=True, quote=quote)
    opts.update(
        models=MODELS[:1],
        reduced=True,
        approved_hash=plan["plan_hash"],
        max_requests=24,
        max_usd="0.24",
    )
    await run_campaign(**opts)

    class RateLimit(RemoteError):
        detail = "openrouter_http_429"

    async def limited(**kwargs):
        await opts["execute"](**kwargs)
        raise RateLimit("limited")

    with pytest.raises(RateLimit):
        await run_campaign(**{**opts, "execute": limited}, stage="full")
    rid = calls[-1]["request_id"]
    opts.update(stage="full", replace_429=rid)
    with pytest.raises(RemoteError, match="campaign_not_approved"):
        await run_campaign(**opts)
    opts["approved_hash"] = "invalid"
    with pytest.raises(RemoteError, match="openrouter_host_upgrade_required"):
        await run_campaign(**opts)
    opts["verify_limit"] = lambda **kwargs: None
    with pytest.raises(RemoteError, match="unresolved_request"):
        await run_campaign(**opts)
    with pytest.raises(RemoteError, match="unresolved_request"):
        resume_quote(opts["directory"], "test", plan, opts["verify_limit"])

    def verify(**kwargs):
        assert kwargs == dict(request_id=rid, model=MODELS[0], quote_hash="policy1")
        return "0.01"

    opts["verify_limit"] = verify
    preview = resume_quote(opts["directory"], "test", plan, verify)
    assert preview["remaining_requests"] == 23
    assert preview["remaining_usd"] == "0.23"
    assert preview["max_requests"] == 25
    assert preview["max_usd"] == "0.241"
    assert preview["replace_429"] == rid
    opts["approved_hash"] = preview["plan_hash"]
    with pytest.raises(RemoteError, match="replacement_limit"):
        await run_campaign(**opts)
    opts.update(max_requests=25, max_usd=preview["max_usd"])
    report = await run_campaign(**opts)
    assert report["status"] == "completed"
    assert report["requests"] == 24
    assert report["rate_limit_receipt"] == rid
    assert len(calls) == len({c["request_id"] for c in calls}) == 25


async def test_rate_limit_hold_survives_stopped_resume(config):
    from venom_module_cooperation_lab.language.remote import resume_quote

    opts, calls = config
    plan = plan_campaign(models=MODELS[:1], reduced=True, quote=quote)
    opts.update(
        models=MODELS[:1],
        reduced=True,
        approved_hash=plan["plan_hash"],
        max_requests=1,
        max_usd="0.01",
    )

    class RateLimit(RemoteError):
        detail = "openrouter_http_429"

    async def limited(**kwargs):
        await opts["execute"](**kwargs)
        raise RateLimit("limited")

    with pytest.raises(RateLimit):
        await run_campaign(**{**opts, "execute": limited})

    def verify(**kwargs):
        return "0.01"

    preview = resume_quote(opts["directory"], "test", plan, verify)
    stopped = await run_campaign(
        **{
            **opts,
            "stage": "full",
            "approved_hash": preview["plan_hash"],
            "max_requests": preview["max_requests"],
            "max_usd": preview["max_usd"],
            "verify_limit": verify,
            "replace_429": preview["replace_429"],
            "stop": lambda: True,
        }
    )
    assert stopped["requests"] == 0
    assert stopped["rate_limit_receipt"] == calls[0]["request_id"]
    for limits in ({"max_requests": 2}, {"max_usd": "0.02"}):
        with pytest.raises(RemoteError, match="replacement_limit"):
            await run_campaign(**{**opts, **limits})
    assert len(calls) == 1
    report = await run_campaign(**{**opts, "max_requests": 2, "max_usd": "0.02"})
    assert report["status"] == "pilot_complete"
    assert len(calls) == 2
    assert calls[0]["request_id"] != calls[1]["request_id"]


async def test_remote_original_scores_and_instructions(config, monkeypatch):
    from venom_module_cooperation_lab.language import remote

    opts, calls = config
    pilot = await run_campaign(**opts)
    assert "instructions" not in pilot
    assert pilot["versions"]["result"] == "sal-w1-result-v1"
    monkeypatch.setattr(remote, "_evaluate", lambda *_: pytest.fail("regraded"))
    evidence = report_campaign(
        directory=opts["directory"], campaign_id="test", evidence=True
    )
    for row, call in zip(evidence["rows"], calls, strict=True):
        instruction = evidence["instructions"][row["prompt_sha256"]]
        assert instruction == call["user"]
        assert remote._digest(instruction) == row["prompt_sha256"]
        assert row["passed"]
        assert all(row["checks"].values())
    assert await run_campaign(**opts) == pilot
    assert len(calls) == 2
    import sqlite3
    from contextlib import closing

    path = opts["directory"] / "test" / "receipts.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE calls SET result=json_remove(result, '$.original')")
    with pytest.raises(RemoteError, match="language_evidence_incomplete"):
        report_campaign(directory=opts["directory"], campaign_id="test")


async def test_pre_r1b_remote_read_is_non_mutating(config):
    import sqlite3
    from contextlib import closing

    from venom_module_cooperation_lab.language.remote import _unversioned

    opts, calls = config
    pilot = await run_campaign(**opts)
    path = opts["directory"] / "test" / "receipts.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        data = json.loads(db.execute("SELECT data FROM plan").fetchone()[0])
        db.execute("UPDATE plan SET data=?", (json.dumps(_unversioned(data)),))
        db.execute("DROP TABLE instructions")
        for key, raw in db.execute("SELECT id,result FROM calls").fetchall():
            result = json.loads(raw)
            del result["original"]
            db.execute(
                "UPDATE calls SET result=? WHERE id=?", (json.dumps(result), key)
            )
    before = path.read_bytes()
    report = report_campaign(
        directory=opts["directory"], campaign_id="test", evidence=True
    )
    assert "versions" not in report
    assert "instructions" not in report
    assert report["passed"] == pilot["passed"]
    assert path.read_bytes() == before
    assert len(calls) == 2


async def test_remote_resume_checks_frozen_instructions(config):
    import sqlite3
    from contextlib import closing

    opts, calls = config
    await run_campaign(**opts)
    path = opts["directory"] / "test" / "receipts.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE instructions SET content='changed'")
    with pytest.raises(RemoteError, match="campaign_plan_changed"):
        await run_campaign(**opts, stage="full")
    assert len(calls) == 2


@pytest.mark.parametrize("limit", [None, 2])
async def test_remote_research_lock(config, limit):
    opts, calls = config
    study = dict(
        hypothesis="JSON vs EN",
        baseline="bench_en",
        candidate="bench_json",
        direction="at_most",
        threshold_pp=0,
        min_cases=1,
        max_calls=limit,
        development_cases=["paired_latency_a"],
        excluded_cases=["paired_pools_a"],
    )
    plan = plan_campaign(models=MODELS, quote=quote, reduced=True, research=study)
    opts.update(reduced=True, research=study, approved_hash=plan["plan_hash"])
    with pytest.raises(RemoteError, match="campaign_not_approved"):
        await run_campaign(**{**opts, "research": {**study, "threshold_pp": 1}})
    assert not calls
    pilot = await run_campaign(**opts)
    assert pilot["research"] == plan["research"]
    assert pilot["outcome"]["criterion_met"] is None
    if limit:
        assert pilot["issue"] == "research_limit_reached"
        assert not pilot["resumable"]
        with pytest.raises(RemoteError, match="research_limit_reached"):
            await run_campaign(**opts, stage="full")
        assert len(calls) == 2
    else:
        changed = {**study, "hypothesis": "Another question"}
        new_plan = plan_campaign(
            models=MODELS, quote=quote, reduced=True, research=changed
        )
        with pytest.raises(RemoteError, match="campaign_plan_changed"):
            await run_campaign(
                **{**opts, "research": changed, "approved_hash": new_plan["plan_hash"]},
                stage="full",
            )
        assert len(calls) == 2
        result = await run_campaign(**opts, stage="full")
        assert result["outcome"] == dict(
            metric="b2_delta_pp", cases=1, value=0, criterion_met=True
        )
        assert len(calls) == 48
