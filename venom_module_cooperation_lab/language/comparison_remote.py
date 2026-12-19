"""R10 paired reference questions. Never forward a local response or transcript."""

import asyncio
import time
from decimal import Decimal

from fastapi import Request

from ..errors import LabError
from ..storage import LabStore
from . import channel, laws, path_budget, remote_path
from .remote import _usd, receipt_id
from .service import Matrix, fingerprint
from .store import State

_SAMPLES = {
    channel.PROTOCOL: (("route1", "route2"), ("en", "json"), "B"),
    laws.PROTOCOL: (("safe", "conflict"), ("blind", "full"), "D"),
}
_CHANGED = "language_plan_changed"


def _sample(matrix: Matrix) -> list[State]:
    protocol = matrix.protocol()
    if matrix.w2_seed is None or protocol not in _SAMPLES:
        raise LabError("invalid_path_step", 422)
    cases, variants, _ = _SAMPLES[protocol]
    steps = [
        s
        for s in matrix.steps()
        if s["channel"] == "reference"
        and s["case"] in cases
        and s["variant"] in variants
        and s["protocol"] == protocol
    ]
    if len(steps) != len(cases) * len(variants):
        raise LabError(_CHANGED)
    return steps


def _call(step: State, remote: str) -> remote_path.Step:
    prompt = channel.render(step, "")
    protocol = step["protocol"]
    ticket = "r10-" + fingerprint(
        [protocol, channel.versions(protocol), step["id"], prompt]
    )
    return remote_path.Step(remote, _SAMPLES[protocol][2], ticket, prompt, 192)


def _records(store: LabStore, matrix: Matrix, remote: str) -> State:
    from .comparison import _archive

    archive = _archive(store, remote)
    found = {}
    for step in _sample(matrix):
        call = _call(step, remote)
        saved = archive.get(call.ticket)
        if saved is None:
            continue
        receipt = saved["receipt"]
        if (
            saved["prompt"] != call.user
            or receipt["model"] != remote
            or saved["versions"] != channel.versions(step["protocol"])
            or receipt["provider"] != saved["offer"]["provider"]
            or receipt["receipt_id"] != receipt_id(remote, call.ticket)
            or saved["receipt_digest"] != fingerprint(receipt)
        ):
            raise LabError(_CHANGED)
        found[step["id"]] = receipt
    return found


def needs_route(store: LabStore, matrix: Matrix, remote: str) -> bool:
    return len(_records(store, matrix, remote)) < len(_sample(matrix))


def plan(store: LabStore, matrix: Matrix, remote: str, calls: int, usd: str) -> State:
    records = _records(store, matrix, remote)
    steps = _sample(matrix)
    missing = [_call(s, remote) for s in steps if s["id"] not in records]
    providers = {r["provider"] for r in records.values()}
    reason = "complete"
    offers: list[State] = []
    cost = Decimal(0)
    if len(missing) > calls:
        reason = "calls"
    elif path_budget.used_tickets(store, remote, [s.ticket for s in missing]):
        reason = "receipt_missing"
    elif missing:
        ledger = path_budget.summary(store, "openrouter", remote)
        stage = missing[0].stage
        offers = [remote_path.quote_step(call) for call in missing]
        providers.update(o["provider"] for o in offers)
        cost = (
            Decimal(
                sum(path_budget._cost("openrouter", o["estimated_usd"]) for o in offers)
            )
            / 10**12
        )
        if (
            len(providers) != 1
            or ledger["pending"]
            or ledger["blocked"]
            or ledger["usd"] >= ledger["max_usd"]
            or len(missing) + ledger["stages"][stage] > ledger["stage_limits"][stage]
            or sum(o["tokens"] for o in offers) + ledger["tokens"]
            > ledger["max_tokens"]
            or cost + Decimal(str(ledger["usd"])) > Decimal(str(ledger["max_usd"]))
        ):
            reason = "route_or_limit"
        elif cost > _usd(usd):
            reason = "usd"
        else:
            reason = "ready"
    data = {
        "calls": len(missing) if reason == "ready" else 0,
        "maximum_usd": str(cost),
        "offers": offers if reason == "ready" else [],
        "reason": reason,
        "reused": len(records),
        "reused_cost": str(
            sum((_usd(r["cost_usd"]) for r in records.values()), Decimal(0))
        ),
        "total": len(steps),
        "ids": [r["receipt_id"] for r in records.values()],
        "sample": [s["id"] for s in steps],
        "providers": sorted(providers),
    }
    return dict(
        **data, digest=fingerprint([matrix.config(), remote, calls, usd, data, records])
    )


async def execute(
    request: Request,
    store: LabStore,
    matrix: Matrix,
    remote: str,
    plan: State,
    approval: str,
    stop: asyncio.Event,
) -> None:
    from .comparison import _archive

    records = _records(store, matrix, remote)
    missing = [s for s in _sample(matrix) if s["id"] not in records]
    if plan["reason"] != "ready" or len(missing) != len(plan["offers"]):
        raise LabError(_CHANGED)
    for step, offer in zip(missing, plan["offers"], strict=True):
        if stop.is_set() or await request.is_disconnected():
            raise LabError("campaign_stopped")
        call = _call(step, remote)
        receipt = await remote_path.execute_step(
            request, store, stop, call, offer["approved_hash"]
        )
        _archive(
            store,
            remote,
            {
                "ticket": call.ticket,
                "receipt": receipt,
                "receipt_digest": fingerprint(receipt),
                "prompt": call.user,
                "versions": channel.versions(step["protocol"]),
                "offer": offer,
                "approval": approval,
                "created": time.time(),
            },
        )


def metrics(
    store: LabStore, matrix: Matrix, remote: str, local_results: State
) -> State:
    records = _records(store, matrix, remote)
    rows = []
    local_tokens: int | None = 0
    remote_tokens = 0
    cost = Decimal(0)
    for step in _sample(matrix):
        key = step["id"]
        local = local_results.get(key)
        receipt = records.get(key)
        if not local or not receipt or local.get("error"):
            raise LabError("language_evidence_incomplete")
        if local["prompt_sha256"] != fingerprint(channel.render(step, "")):
            raise LabError(_CHANGED)
        if local.get("input_tokens") is None or local.get("output_tokens") is None:
            local_tokens = None
        elif local_tokens is not None:
            local_tokens += local["input_tokens"] + local["output_tokens"]
        usage = receipt["usage"]
        remote_tokens += usage["prompt_tokens"] + usage["completion_tokens"]
        cost += _usd(receipt["cost_usd"])
        rows.append(
            {
                "case": step["case"],
                "variant": step["variant"],
                "local": channel.score(step, local)["passed"],
                "remote": channel.score(step, receipt)["passed"],
            }
        )
    return {
        "rows": rows,
        "local_passed": sum(r["local"] for r in rows),
        "remote_passed": sum(r["remote"] for r in rows),
        "total": len(rows),
        "local_tokens": local_tokens,
        "remote_tokens": remote_tokens,
        "cost": str(cost),
        "providers": sorted({r["provider"] for r in records.values()}),
        "ids": [r["receipt_id"] for r in records.values()],
    }
