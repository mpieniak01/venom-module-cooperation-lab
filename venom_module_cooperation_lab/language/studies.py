"""R10. One approval for matched evidence, with separate local and API budgets."""

import asyncio
import re
import time
from contextlib import nullcontext
from decimal import Decimal
from typing import Literal

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field
from venom_core.api.operator_origin import require_operator_origin

from ..errors import LabError
from . import (
    campaign,
    comparison,
    comparison_remote,
    comparison_studies,
    remote_api,
    turing,
)
from .remote import RemoteError
from .service import LanguageService, Matrix, fingerprint
from .store import State


class Study(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    local: str = Field(min_length=1, max_length=256)
    peer: str = Field(min_length=1, max_length=256)
    goal: Literal["exchange", "channel", "laws", "turing", "live"]
    backend: Literal["local", "openrouter"]
    calls: int = Field(ge=1, le=512)
    usd: str = Field(pattern=r"^0(?:\.(?:0\d{0,11}|10{0,11}))?$")


class Approval(Study):
    digest: str = Field(pattern="^[a-f0-9]{64}$")


def _batches(service: LanguageService, p: Study) -> list[Matrix]:
    if p.backend == "openrouter":
        if p.goal not in ("channel", "laws"):
            raise LabError("invalid_language_matrix", 422)
        if not re.fullmatch(r"[a-zA-Z0-9._-]+/[a-zA-Z0-9._:-]+", p.peer):
            raise LabError("invalid_language_matrix", 422)
        return [
            campaign.target(
                campaign.Campaign(
                    model=p.local,
                    goal="channel" if p.goal == "channel" else "laws",
                    budget=120,
                )
            )
        ]
    if p.goal == "turing" and not turing.available(service.store.base.root):
        raise LabError("language_evidence_incomplete")
    models = {m["model_id"]: m["digest"] for m in service.models()}
    if (
        not models.get(p.local)
        or not models.get(p.peer)
        or models[p.local] == models[p.peer]
    ):
        raise LabError("invalid_language_matrix", 422)
    return comparison_studies.matrices(p.goal, [p.local, p.peer])


def _sources(service: LanguageService, batches: list[Matrix]) -> list[State]:
    snapshots = []
    for batch in batches:
        sources = campaign.evidence(service, batch, exact=True)
        snapshots.append(service.snapshot(sources[0]["id"]) if sources else {})
    return snapshots


def _decision(
    service: LanguageService, p: Study, batch: Matrix, sources: list[State], paid: State
) -> State:
    if p.backend == "local":
        return comparison_studies.decision(p.goal, [p.local, p.peer], sources)
    if not sources[0] or paid["reused"] != paid["total"]:
        return {
            "recommendation": "insufficient",
            "metrics": [],
            "limitation": "remote_subset",
        }
    data = comparison_remote.metrics(
        service.store.base, batch, p.peer, sources[0]["results"]
    )
    return {
        "recommendation": "descriptive",
        "limitation": "remote_subset",
        "metrics": [
            {"key": k, "first": data["local_" + k], "second": data["remote_" + k]}
            for k in ("passed", "tokens")
        ]
        + [{"key": "total", "first": data["total"], "second": data["total"]}],
        "evidence": data,
    }


def _plan(
    service: LanguageService, p: Study, batches: list[Matrix]
) -> tuple[State, State]:
    checks = [service.preview(b) for b in batches]
    sources = _sources(service, batches)
    missing = sum(c["calls"] for c, s in zip(checks, sources, strict=True) if not s)
    paid: State = {}
    if p.backend == "openrouter":
        paid = comparison_remote.plan(
            service.store.base, batches[0], p.peer, max(0, p.calls - missing), p.usd
        )
    calls = missing + paid.get("calls", 0)
    reason = paid.get("reason", "complete")
    if missing > p.calls:
        reason = "calls"
    elif reason == "complete" and missing:
        reason = "ready"
    data = {
        "version": "study-v1",
        "request": p.model_dump(exclude={"digest"}),
        "calls": calls if reason == "ready" else 0,
        "maximum_usd": paid.get("maximum_usd", "0"),
        "reused": sum(s.get("done", 0) for s in sources) + paid.get("reused", 0),
        "reason": reason,
        "decision": _decision(service, p, batches[0], sources, paid),
        "sources": [s.get("id") for s in sources],
        "plans": [c["digest"] for c in checks],
    }
    return dict(
        **data,
        digest=fingerprint(
            [data, paid.get("digest"), [fingerprint(s.get("results")) for s in sources]]
        ),
    ), paid


async def _run(
    service: LanguageService,
    request: Request,
    p: Approval,
    batches: list[Matrix],
    plan: State,
    paid: State,
    stop: asyncio.Event,
) -> State:
    store = service.store.base
    for i, batch in enumerate(batches):
        if stop.is_set() or await request.is_disconnected():
            raise LabError("campaign_stopped")
        if not plan["sources"][i]:
            await comparison.run_local(
                service,
                batch,
                plan["plans"][i],
                fingerprint([p.digest, i]),
                stop,
                request,
            )
    sources = _sources(service, batches)
    if (
        not all(sources)
        or [s["digest"] for s in sources] != plan["plans"]
        or any(
            expected and expected != source["id"]
            for expected, source in zip(plan["sources"], sources, strict=True)
        )
    ):
        raise LabError("language_plan_changed")
    if paid.get("calls"):
        await comparison_remote.execute(
            request, store, batches[0], p.peer, paid, p.digest, stop
        )
    decision = _decision(
        service, p, batches[0], sources, {**paid, "reused": paid.get("total")}
    )
    names = {m["model_id"]: m["artifact"] for m in service.models()}
    spent = Decimal(decision.get("evidence", {}).get("cost", "0")) - Decimal(
        paid.get("reused_cost", "0")
    )
    result = {
        **plan,
        "approval": plan["digest"],
        "decision": decision,
        "created": time.time(),
        "spent_usd": str(spent),
        "used": plan["calls"],
        "local_name": names[p.local],
        "peer_name": p.peer if paid else names[p.peer],
        "sources": [s["id"] for s in sources],
    }
    del result["digest"]
    comparison.history(store, result)
    return result


async def compare(service: LanguageService, request: Request, p: Study) -> State:
    require_operator_origin(request, "openrouter_local_operator_required")
    state = request.app.state
    if getattr(state, "sal_remote_active", None) or service.active:
        raise LabError("campaign_busy")
    stop = asyncio.Event()
    state.sal_remote_active = ("r10", stop)
    try:
        batches = _batches(service, p)
        needs_route = p.backend == "openrouter" and comparison_remote.needs_route(
            service.store.base, batches[0], p.peer
        )
        async with (
            remote_api._host().temporary_routes([p.peer])
            if needs_route
            else nullcontext()
        ):
            plan, paid = _plan(service, p, batches)
            if not isinstance(p, Approval):
                return plan
            if plan["digest"] != p.digest:
                raise LabError("language_plan_changed")
            if plan["reason"] != "ready":
                raise LabError("research_limit_reached")
            return await _run(service, request, p, batches, plan, paid, stop)
    except RemoteError as exc:
        raise LabError(str(exc)) from exc
    finally:
        state.sal_remote_active = None
