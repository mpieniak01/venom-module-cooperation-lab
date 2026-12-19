"""R13–R20. Bounded validation and isolated fallback using existing lab receipts."""

import asyncio
import time
from contextlib import nullcontext
from decimal import Decimal
from types import ModuleType
from typing import Literal

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field
from venom_core.api.operator_origin import require_operator_origin

from ..errors import LabError
from ..runner import OWNER
from ..storage import LabStore
from . import (
    campaign,
    coding_tasks,
    comparison,
    cross,
    direct_channel,
    direct_tasks,
    order_channel,
    order_tasks,
    path_budget,
    pool_channel,
    pool_formats,
    probe_channel,
    probe_tasks,
    remote_api,
    remote_path,
    routing_channel,
    routing_tasks,
    search_channel,
    search_tasks,
    validation,
)
from . import (
    coding_comparison as coding,
)
from .remote import RemoteError, _usd, receipt_id
from .reports import original_score
from .service import LanguageService, Matrix, fingerprint, instruction
from .store import State

VERSION = "r13-csv-v1"
DIRECT = "r16-direct-v1"
SEARCH = "r17-search-v1"
PROBE = "r18-probe-v1"
POOL = "r19-pool-v1"
ORDER = "r20-order-v1"
LOCAL = (DIRECT, SEARCH, PROBE, POOL, ORDER)
LOCAL_PROTOCOLS = (
    direct_channel.PROTOCOL,
    search_channel.PROTOCOL,
    order_channel.PROTOCOL,
    pool_channel.PROTOCOL,
    probe_channel.PROTOCOL,
)
ROUTING = "r15-routing-v1"
CASES = ["paired_workers_b", "paired_latency_b"]
QWEN, GPT = cross.MODELS


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    local: str = Field(min_length=1, max_length=256)


class Approval(Selection):
    digest: str = Field(pattern="^[a-f0-9]{64}$")


def latest(
    store: LabStore, local: str | None = None, *, version: str = VERSION
) -> State:
    return next(
        (
            r
            for r in comparison.history(store, retained=True)
            if r.get("version") == version and (local is None or r["local"] == local)
        ),
        {},
    )


def _chain(step: State, prompt: str) -> list[remote_path.Step]:
    if step.get("protocol") in LOCAL_PROTOCOLS:
        return []
    if "task" in step:
        routing = step["protocol"] == routing_channel.PROTOCOL
        version = ROUTING if routing else coding.VERSION
        return [
            remote_path.Step(
                QWEN if routing and step["stage"] == "B" else GPT,
                step["stage"],
                version + "-" + fingerprint([step["task"], prompt]),
                prompt,
            )
        ]
    read = step["role"] == "B1"
    return [
        remote_path.Step(
            m,
            "B" if read else "C",
            VERSION + "-" + fingerprint([prompt, step["role"]]),
            prompt,
            768,
        )
        for m in (cross.MODELS if read else (GPT,))
    ]


def _saved(store: LabStore, calls: list[remote_path.Step]) -> State:
    result = {}
    for model in cross.MODELS:
        archive = comparison._archive(store, model)
        saved = {}
        for call in calls:
            if call.model != model or call.ticket not in archive:
                continue
            data = archive[call.ticket]
            receipt = data["receipt"]
            if (
                data["prompt"] != call.user
                or receipt["model"] != model
                or receipt["provider"] != data["offer"]["provider"]
                or receipt["receipt_id"] != receipt_id(model, call.ticket)
                or data["receipt_digest"] != fingerprint(receipt)
            ):
                raise LabError("language_plan_changed")
            saved[call.ticket] = data
        result[model] = saved
    return result


def _plan(
    store: LabStore, basis: State, calls: list[remote_path.Step], saved: State
) -> State:
    routes = {}
    for model in cross.MODELS:
        missing = [
            c for c in calls if c.model == model and c.ticket not in saved[model]
        ]
        routes[model] = cross.quote_missing(store, model, missing, saved[model])
    maximum = sum(_usd(o["maximum_usd"]) for o in routes.values())
    held = sum(
        (_usd(v) for o in routes.values() for v in o["holds"].values()), Decimal(0)
    )
    prior = sum(
        _usd(r["receipt"]["cost_usd"])
        for batch in saved.values()
        for r in batch.values()
    )
    if maximum + prior + held > cross.LIMIT:
        raise LabError("pilot_budget_exhausted")
    plan = dict(
        **basis,
        routes=routes,
        maximum_usd=str(maximum),
        held_usd=str(held),
        calls=sum(r["calls"] for r in routes.values()),
    )
    plan["digest"] = fingerprint([plan, saved])
    return plan


async def _fetch(
    request: Request,
    store: LabStore,
    stop: asyncio.Event,
    call: remote_path.Step,
    plan: State,
    counts: State,
) -> State:
    if counts["used"]:
        await asyncio.sleep(cross.PAUSE)
    if stop.is_set() or await request.is_disconnected():
        raise LabError("campaign_stopped")
    offer = plan["routes"][call.model]["offers"][call.ticket]
    receipt = await remote_path.execute_step(
        request, store, stop, call, offer["approved_hash"]
    )
    comparison._archive(
        store,
        call.model,
        {
            "ticket": call.ticket,
            "receipt": receipt,
            "receipt_digest": fingerprint(receipt),
            "prompt": call.user,
            "offer": offer,
            "approval": plan["digest"],
            "created": time.time(),
        },
    )
    counts["used"] += 1
    counts["spent"] += _usd(receipt["cost_usd"])
    return receipt


def _tasks(step: State) -> ModuleType:
    if step.get("protocol") == probe_channel.PROTOCOL:
        return probe_tasks
    if step.get("protocol") in LOCAL_PROTOCOLS:
        return (
            search_tasks
            if step["protocol"] == search_channel.PROTOCOL
            else direct_tasks
        )
    return (
        routing_tasks
        if step.get("protocol") == routing_channel.PROTOCOL
        else coding_tasks
    )


def _audit(step: State, attempts: list[State]) -> State:
    tasks = _tasks(step)
    # The answer key is used only after the routing loop has finished.
    for attempt in attempts:
        for field in ("raw", "normalized"):
            text = attempt.pop(field)
            attempt[field] = (
                tasks.passed(step["task"], text)
                if "task" in step
                else original_score(step, {"text": text, "error": None})["passed"]
            )
    last = attempts[-1]
    return {
        "case": step["case"],
        "role": step["role"],
        "attempts": attempts,
        "raw": attempts[0]["raw"],
        "passed": last["action"] not in {"escalate", "reject"} and last["normalized"],
        "path": " → ".join(a["model"] + " · " + a["action"] for a in attempts),
        "seconds": round(sum(a["seconds"] for a in attempts), 4),
    }


def _attempt(step: State, prompt: str, text: str, **meta: object) -> State:
    start = time.perf_counter()
    verdict = (
        coding.verdict(
            step["task"],
            text,
            _tasks(step).validate,
        )
        if "task" in step
        else validation.validate(prompt, text)
    )
    if step.get("protocol") in LOCAL_PROTOCOLS and verdict["action"] == "escalate":
        verdict["action"] = "reject"
    return dict(
        **meta,
        action=verdict["action"],
        reason=verdict["reason"],
        validation_ms=round((time.perf_counter() - start) * 1000, 4),
        raw=text,
        normalized=verdict["text"],
    )


def _algorithm_rows(version: str) -> list[State]:
    channel = {
        DIRECT: direct_channel,
        PROBE: probe_channel,
        SEARCH: search_channel,
        ROUTING: routing_channel,
    }[version]
    tasks = _tasks({"protocol": channel.PROTOCOL})
    rows = []
    for key in tasks.TASKS:
        start = time.perf_counter()
        answer = tasks.solve(key)
        elapsed = time.perf_counter() - start
        if answer is None:
            continue
        step = {
            "task": key,
            "case": channel.CASES[0],
            "role": "B",
            "protocol": channel.PROTOCOL,
        }
        attempt = _attempt(
            step,
            tasks.TASKS[key],
            answer,
            model="algorithm",
            id=key,
            seconds=elapsed,
        )
        if attempt["action"] in {"escalate", "reject"}:
            continue
        row = _audit(step, [attempt])
        row["task"] = key
        rows.append(row)
    return rows


def _probe_result(key: str, limit: int, responses: dict[str, str]) -> State:
    trace: State = probe_tasks.trace(key, limit)
    candidate = probe_tasks.solve(key, limit)
    if candidate is None and key not in responses:
        raise LabError("language_plan_changed")
    answer = responses[key] if candidate is None else candidate
    normalized = probe_tasks.validate(key, answer, limit)
    return {
        "limit": limit,
        "local": candidate is None,
        "method": trace["method"],
        "remaining": trace["remaining"],
        "probes": len(trace["probes"]),
        "trace": trace,
        "rejected": normalized is None,
        "passed": normalized is not None and probe_tasks.passed(key, normalized),
    }


def _compare_probes(report: State, state: State) -> None:
    # Each unresolved task has one shared receipt, independent of the probe limit.
    responses = {s["task"]: state["results"][s["id"]]["text"] for s in state["steps"]}
    rows = report["rows"]
    for row in rows:
        row["validation"] = "partial"
        row["comparison"] = [
            _probe_result(row["task"], limit, responses) for limit in (1, 2)
        ]
        first = row["comparison"][0]
        if first["passed"] != row["passed"] or first["local"] != (
            row["attempts"][0]["model"] == "local"
        ):
            raise LabError("language_plan_changed")
    arms = []
    for index in range(2):
        results = [r["comparison"][index] for r in rows]
        local = sum(r["local"] for r in results)
        arms.append(
            {
                "limit": index + 1,
                "final": sum(r["passed"] for r in results),
                "algorithm": len(rows) - local,
                "local_calls": local,
                "extra_probes": sum(r["probes"] for r in results),
                "missed": sum(not r["passed"] and not r["rejected"] for r in results),
                "rejected": sum(r["rejected"] for r in results),
            }
        )
    report.update(arms=arms, extra_probes=arms[0]["extra_probes"])


def _pool_baseline(service: LanguageService, local: str) -> tuple[State, State]:
    prior = latest(service.store.base, local, version=POOL)
    if not prior:
        raise LabError("pool_evidence_required", 409)
    matrix = Matrix(
        models=[local],
        cases=["pool01"],
        variants=["python"],
        w2_profile="pool",
        w2_seed=19,
        max_new_tokens=768,
    )
    sources = campaign.evidence(service, matrix, exact=True)
    if (
        not sources
        or sources[0]["id"] != prior["source"]
        or sources[0]["digest"] != prior["local_digest"]
    ):
        raise LabError("pool_evidence_required", 409)
    state = service.store.get(prior["source"])
    baseline = {}
    for step in state["steps"]:
        task, fmt = step["task"].rsplit("_", 1)
        if fmt != "id":
            continue
        receipt = state["results"][step["id"]]
        if (
            state["instructions"][receipt["prompt_sha256"]]
            != pool_formats.TASKS[step["task"]]
        ):
            raise LabError("language_plan_changed")
        baseline[task] = receipt
    if set(baseline) != set(order_tasks.CASES):
        raise LabError("pool_evidence_required", 409)
    return {
        "source": prior["source"],
        "approval": prior["approval"],
        "receipts_digest": fingerprint(baseline),
    }, baseline


def _probe_metrics(report: State, plan: State, state: State, rows: list[State]) -> None:
    if plan["version"] in LOCAL:
        for row in rows:
            row["validation"] = (
                "full" if row["attempts"][0]["model"] == "algorithm" else "partial"
            )
        report["rejected"] = sum(
            row["attempts"][0]["action"] == "reject" for row in rows
        )
    if plan["version"] == SEARCH:
        for row in rows:
            row["search"] = search_tasks.trace(row["task"])
            if row["search"]["method"] != "direct":
                row["validation"] = "partial"
        report["extra_probes"] = sum(
            row["search"].get("probe") is not None for row in rows
        )
    if plan["version"] == PROBE:
        _compare_probes(report, state)


def _routing_metrics(
    report: State, plan: State, state: State, rows: list[State]
) -> None:
    if plan["version"] == coding.VERSION:
        report["strategies"] = coding.strategies(rows)
    if plan["version"] in (ROUTING, *LOCAL):
        if sorted(r["task"] for r in rows) != sorted(_tasks(state["steps"][0]).TASKS):
            raise LabError("language_plan_changed")
        report.update(
            algorithm=len(rows) - len(state["steps"]),
            local_calls=len(state["steps"]),
            escalations=sum(len(r["attempts"]) > 1 for r in rows),
        )


async def _audit_step(
    request: Request,
    store: LabStore,
    stop: asyncio.Event,
    plan: State,
    saved: State,
    counts: State,
    state: State,
    step: State,
) -> State:
    result = state["results"][step["id"]]
    prompt = state["instructions"][result["prompt_sha256"]]
    if prompt != instruction(step, "", store.root):
        raise LabError("language_plan_changed")
    attempts = [
        _attempt(
            step,
            prompt,
            result["text"],
            model="local",
            id=step["id"],
            seconds=result["seconds"],
        )
    ]
    for call in _chain(step, prompt):
        if attempts[-1]["action"] != "escalate":
            break
        if call.ticket in plan["routes"][call.model]["holds"]:
            continue
        cached = saved[call.model].get(call.ticket)
        receipt = (
            cached["receipt"]
            if cached
            else await _fetch(request, store, stop, call, plan, counts)
        )
        attempts.append(
            _attempt(
                step,
                prompt,
                receipt["text"],
                model=call.model,
                id=receipt["receipt_id"],
                seconds=receipt["elapsed_ms"] / 1000,
                cost_usd=receipt["cost_usd"],
                reused=bool(cached),
            )
        )
    row = _audit(step, attempts)
    if plan["version"] in (ROUTING, *LOCAL):
        row["task"] = step["task"]
        if attempts[-1]["action"] == "escalate":
            row["path"] += " → rejected"
    elif "task" in step:
        row.update(task=step["task"], baseline=coding.measure(step["task"]))
    return row


def _paired(
    store: LabStore, plan: State, state: State, matrix: Matrix, saved: State
) -> State:
    local = matrix.models[0]
    expected = (
        order_channel.schedule(local, 20)
        if plan["version"] == ORDER
        else pool_channel.schedule(local, 19)
    )
    if state["steps"] != expected:
        raise LabError("language_plan_changed")
    receipts = {}
    for step in state["steps"]:
        result = state["results"][step["id"]]
        if result.get("error") or state["instructions"][
            result["prompt_sha256"]
        ] != instruction(step, "", store.root):
            raise LabError("language_plan_changed")
        receipts[step["task"]] = result
    metrics = (
        dict(baseline=plan["baseline"], **order_tasks.metrics(receipts, saved))
        if plan["version"] == ORDER
        else pool_formats.metrics(receipts)
    )
    paired = dict(
        version=plan["version"],
        approval=plan["digest"],
        created=time.time(),
        local=local,
        local_name=state["identities"][local]["artifact"],
        source=state["id"],
        local_digest=state["digest"],
        used=0,
        spent_usd="0",
        held_usd="0",
        maximum_usd="0",
        **metrics,
    )
    comparison.history(store, paired)
    return paired


async def _dispatch(
    service: LanguageService,
    request: Request,
    stop: asyncio.Event,
    plan: State,
    matrix: Matrix,
    saved: State,
) -> State:
    store = service.store.base
    if not plan["source"]:
        await comparison.run_local(
            service,
            matrix,
            plan["local_digest"],
            fingerprint([plan["version"], plan["local_digest"], plan.get("supersedes")])
            if plan.get("supersedes")
            else fingerprint([plan["version"], plan["local_digest"]]),
            stop,
            request,
        )
    sources = campaign.evidence(service, matrix, exact=True)
    if not sources or (plan["source"] and sources[0]["id"] != plan["source"]):
        raise LabError("language_plan_changed")
    state = service.store.get(sources[0]["id"])
    if plan["version"] in (POOL, ORDER):
        return _paired(store, plan, state, matrix, saved)
    for model, route in plan["routes"].items():
        for ticket in route["pending"]:
            path_budget.retain_rejection(store, model, ticket, route["holds"][ticket])
    rows = (
        _algorithm_rows(plan["version"]) if plan["version"] in (ROUTING, *LOCAL) else []
    )
    counts: State = {"used": 0, "spent": Decimal(0)}
    for step in state["steps"]:
        row = await _audit_step(request, store, stop, plan, saved, counts, state, step)
        rows.append(row)
    attempts = [a for r in rows for a in r["attempts"]]
    report = {
        "version": plan["version"],
        "approval": plan["digest"],
        "created": time.time(),
        "local": matrix.models[0],
        "local_name": state["identities"][matrix.models[0]]["artifact"],
        "source": state["id"],
        "local_digest": state["digest"],
        "rows": rows,
        "raw": sum(r["raw"] for r in rows),
        "final": sum(r["passed"] for r in rows),
        "repairs": sum(a["action"] == "repair" and a["normalized"] for a in attempts),
        "missed": sum(
            a["action"] not in {"escalate", "reject"} and not a["normalized"]
            for a in attempts
        ),
        "unnecessary": sum(
            a["action"] in {"escalate", "reject"} and a["raw"] for a in attempts
        ),
        "used": counts["used"],
        "spent_usd": str(counts["spent"]),
        "held_usd": plan["held_usd"],
        "maximum_usd": plan["maximum_usd"],
    }
    _routing_metrics(report, plan, state, rows)
    _probe_metrics(report, plan, state, rows)
    comparison.history(store, report)
    return report


async def _remote_plan(
    service: LanguageService,
    request: Request,
    p: Selection,
    stop: asyncio.Event,
    basis: State,
    matrix: Matrix,
) -> State:
    store = service.store.base
    calls = [
        c for s in matrix.steps() for c in _chain(s, instruction(s, "", store.root))
    ]
    saved = _saved(store, calls)
    needed = [
        m
        for m in cross.MODELS
        if any(c.model == m and c.ticket not in saved[m] for c in calls)
    ]
    async with remote_api._host().temporary_routes(needed) if needed else nullcontext():
        plan = _plan(store, basis, calls, saved)
        if not isinstance(p, Approval):
            return plan
        if plan["digest"] != p.digest:
            raise LabError("language_plan_changed")
        return await _dispatch(service, request, stop, plan, matrix, saved)


async def _local_plan(
    service: LanguageService,
    request: Request,
    p: Selection,
    stop: asyncio.Event,
    basis: State,
    matrix: Matrix,
) -> State:
    version = basis["version"]
    plan = dict(**basis, routes={}, calls=0, maximum_usd="0", held_usd="0")
    baseline: State = {}
    if version == ORDER:
        plan["baseline"], baseline = _pool_baseline(service, p.local)
    plan["digest"] = fingerprint(plan)
    if not isinstance(p, Approval):
        return plan
    if plan["digest"] != p.digest:
        raise LabError("language_plan_changed")
    return await _dispatch(service, request, stop, plan, matrix, baseline)


def _matrix(p: Selection, version: str) -> Matrix:
    profiles: dict[
        str,
        tuple[
            Literal["order", "pool", "probe", "search", "direct", "routing", "coding"],
            int,
        ],
    ] = {
        DIRECT: ("direct", 16),
        ORDER: ("order", 20),
        POOL: ("pool", 19),
        PROBE: ("probe", 18),
        SEARCH: ("search", 17),
        ROUTING: ("routing", 15),
    }
    profile, seed = profiles.get(version, ("coding", 14))
    matrix = (
        Matrix(
            models=[p.local],
            cases=[profile + "01"],
            variants=["python"],
            w2_profile=profile,
            w2_seed=seed,
            max_new_tokens=768,
        )
        if version != VERSION
        else Matrix(models=[p.local], cases=CASES, variants=["bench_csv"], screen=True)
    )
    return matrix


def _completed(p: Selection, prior: State) -> State:
    if isinstance(p, Approval):
        raise LabError("language_plan_changed")
    return {
        "local_calls": 0,
        "calls": 0,
        "maximum_usd": "0",
        "digest": prior["approval"],
        "complete": True,
        "report": prior,
    }


async def run(
    service: LanguageService,
    request: Request,
    p: Selection,
    *,
    version: str = VERSION,
) -> State:
    require_operator_origin(request, "openrouter_local_operator_required")
    store = service.store.base
    store._access(OWNER, "language.read" if version in LOCAL else "language.remote")
    state = request.app.state
    if getattr(state, "sal_remote_active", None) or service.active:
        raise LabError("campaign_busy")
    prior = latest(store, p.local, version=version)
    if prior and version != POOL:
        return _completed(p, prior)
    stop = asyncio.Event()
    state.sal_remote_active = (version.split("-")[0], stop)
    try:
        matrix = _matrix(p, version)
        preview = service.preview(matrix)
        sources = campaign.evidence(service, matrix, exact=True)
        if (
            prior
            and sources
            and sources[0]["id"] == prior["source"]
            and sources[0]["digest"] == prior["local_digest"]
        ):
            return _completed(p, prior)
        if not sources and preview.get("blocked"):
            raise LabError("pilot_budget_exhausted")
        basis = {
            "version": version,
            "local_digest": preview["digest"],
            "local_calls": 0 if sources else preview["calls"],
            "source": sources[0]["id"] if sources else None,
        }
        if prior:
            basis["supersedes"] = prior["approval"]
        if version in LOCAL:
            return await _local_plan(service, request, p, stop, basis, matrix)
        return await _remote_plan(service, request, p, stop, basis, matrix)
    except RemoteError as exc:
        raise LabError(str(exc)) from exc
    finally:
        state.sal_remote_active = None
