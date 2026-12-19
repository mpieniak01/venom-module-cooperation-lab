"""Single approved R2e campaign per model. Never repeat a settled ticket."""

import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from ..errors import LabError
from ..runner import OWNER
from ..storage import LabStore
from . import pilot_quote, remote_api, remote_path
from .remote import Record, RemoteError


class Pilot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model: str
    approved_hash: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")


def _archive(store: LabStore, model: str, entry: Record | None = None) -> list[Record]:
    store._access(OWNER, "language.save" if entry else "language.read")
    with store._lock:
        db = store._connection()
        if entry:
            encoded = json.dumps(entry, ensure_ascii=False)
            with store._transaction("language.save", len(encoded.encode()) + 16384):
                db.execute(
                    "CREATE TABLE IF NOT EXISTS language_r2e_v1 "
                    "(model TEXT,ticket TEXT,evidence TEXT,PRIMARY KEY(model,ticket))"
                )
                db.execute(
                    "INSERT INTO language_r2e_v1 VALUES (?,?,?)",
                    (model, entry["ticket"], encoded),
                )
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='language_r2e_v1'"
        ).fetchone():
            return []
        return [
            json.loads(row[0])
            for row in db.execute(
                "SELECT evidence FROM language_r2e_v1 WHERE model=? ORDER BY rowid",
                (model,),
            )
        ]


def _report(model: str, entries: list[Record]) -> Record:
    steps = pilot_quote._steps(model, False)
    if len(entries) > len(steps) or any(
        entry["ticket"] != step.ticket
        or entry["prompt"] != step.user
        or entry["offer"]["ticket"] != step.ticket
        for step, entry in zip(steps, entries, strict=False)
    ):
        raise RemoteError("invalid_pilot_evidence")
    result = pilot_quote.review(model, [e["receipt"] for e in entries])
    return dict(model=model, entries=entries, **result)


async def _run(
    request: Request, store: LabStore, payload: Pilot, stop: asyncio.Event
) -> Record:
    model = payload.model
    if model not in pilot_quote.MODELS:
        raise LabError("invalid_pilot_model", 422)
    entries = _archive(store, model)
    report = _report(model, entries)
    if not report["next_ticket"]:
        return report
    async with remote_api._host().temporary_routes([model]):
        plan = pilot_quote.quote(model, store, evidence=[e["receipt"] for e in entries])
        if not payload.approved_hash:
            return plan
        if plan["digest"] != payload.approved_hash:
            raise LabError("language_plan_changed")
        steps = pilot_quote._steps(model, False)
        offers = {o["ticket"]: o for o in plan["offers"]}
        while report["next_ticket"]:
            i = len(entries)
            step = steps[i]
            offer = offers[step.ticket]
            if step.ticket != report["next_ticket"]:
                raise LabError("language_plan_changed")
            receipt = await remote_path.execute_step(
                request, store, stop, step, offer["approved_hash"]
            )
            entry = {
                "ticket": step.ticket,
                "plan": plan["digest"],
                "offer": offer,
                "prompt": step.user,
                "receipt": receipt,
                "created": time.time(),
                "seed": plan["seed"],
            }
            entries = _archive(store, model, entry)
            report = _report(model, entries)
            if stop.is_set():
                break
        return report


def register_pilot(router: APIRouter, context: Callable[[Request], Any]) -> None:
    path = "/language/openrouter/r2e"

    @router.get(path)
    def evidence(request: Request, response: Response) -> list[Record]:
        response.headers["Cache-Control"] = "no-store"
        store = context(request)
        return [_report(m, _archive(store, m)) for m in pilot_quote.MODELS]

    @router.post(path)
    async def pilot(request: Request, payload: Pilot) -> Record:
        store = context(request)
        state = request.app.state
        if getattr(state, "sal_remote_active", None):
            raise LabError("campaign_busy")
        stop = asyncio.Event()
        state.sal_remote_active = ("r2e", stop)
        try:
            return await _run(request, store, payload, stop)
        except RemoteError as exc:
            raise LabError(str(exc)) from exc
        finally:
            state.sal_remote_active = None
