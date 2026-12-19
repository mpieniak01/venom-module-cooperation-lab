"""R9: paired W1 screening with one shared, explicitly approved envelope."""

import asyncio
import json
import time
from decimal import Decimal
from typing import Literal

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field

from ..errors import LabError
from ..runner import OWNER
from ..storage import LabStore
from . import campaign, path_budget, remote_api, remote_path
from .evidence import versions
from .remote import RemoteError, _usd, receipt_id
from .reports import local_issue, report
from .service import LanguageService, Matrix, Start, fingerprint, instruction
from .store import State

CASES = ("paired_workers_a", "paired_latency_a")
VERSION = "paired-screen-v1"


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    local: str = Field(min_length=1, max_length=256)
    remote: str = Field(pattern=r"^[a-zA-Z0-9._-]+/[a-zA-Z0-9._:-]+$", max_length=256)
    remote_limit: Literal[192, 768] = 192
    calls: int = Field(ge=1, le=32)
    usd: str = Field(pattern=r"^0(?:\.(?:0\d{0,11}|10{0,11}))?$")


class Consent(Comparison):
    digest: str = Field(pattern="^[a-f0-9]{64}$")


SAVE_ACTION = "language.save"


def _archive(store: LabStore, model: str, entry: State | None = None) -> State:
    store._access(OWNER, SAVE_ACTION if entry else "language.read")
    with store._lock:
        db = store._connection()
        if entry:
            encoded = json.dumps(entry)
            with store._transaction(SAVE_ACTION, len(encoded.encode()) + 16384):
                db.execute(
                    "CREATE TABLE IF NOT EXISTS language_r9 ("
                    "owner TEXT, model TEXT, ticket TEXT, evidence TEXT,"
                    " PRIMARY KEY(owner,model,ticket))"
                )
                db.execute(
                    "INSERT INTO language_r9 VALUES (?,?,?,?)",
                    (OWNER, model, entry["ticket"], encoded),
                )
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='language_r9'"
        ).fetchone():
            return {}
        return {
            r[0]: json.loads(r[1])
            for r in db.execute(
                "SELECT ticket,evidence FROM language_r9 WHERE owner=? AND model=?",
                (OWNER, model),
            )
        }


def _step(store: LabStore, step: State, limit: int) -> remote_path.Step:
    ticket = "r9-" + fingerprint(
        [VERSION, versions(), step]
        if limit == 192
        else [VERSION, versions(), step, limit]
    )
    return remote_path.Step(
        step["model"],
        "B" if step["role"] == "B1" else "C",
        ticket,
        instruction(step, "", store.root),
        limit,
    )


def _result(step: State, receipt: State, limit: int) -> State:
    usage = receipt["usage"]
    result = {
        "text": receipt["text"],
        "stop_reason": receipt.get("finish_reason"),
        "input_tokens": usage["prompt_tokens"],
        "output_tokens": usage["completion_tokens"],
        "error": receipt.get("error"),
    }
    issue = local_issue(step, result, limit)
    if issue == "invalid_response_format":
        result["error"] = issue
    elif issue:
        raise LabError(issue)
    return result


def _scores(rows: list[State], case: str) -> State:
    return {
        r["variant"]: {"read": r["understood"], "patch": r["passed"]}
        for r in rows
        if r["case"] == case
    }


def _remote(store: LabStore, batch: Matrix, archive: State, limit: int) -> State:
    steps = batch.steps()
    results: State = {}
    missing = []
    costs = Decimal(0)
    providers = set()
    ids = []
    for step in steps:
        call = _step(store, step, limit)
        saved = archive.get(call.ticket)
        if not saved:
            missing.append(step)
            continue
        receipt = saved["receipt"]
        if (
            saved["prompt"] != call.user
            or receipt["model"] != call.model
            or saved["versions"] != versions()
            or receipt["provider"] != saved["offer"]["provider"]
            or receipt["receipt_id"] != receipt_id(call.model, call.ticket)
            or saved["receipt_digest"] != fingerprint(receipt)
        ):
            raise LabError("language_plan_changed")
        results[step["id"]] = _result(step, receipt, call.max_tokens)
        providers.add(receipt["provider"])
        ids.append(receipt["receipt_id"])
        costs += _usd(receipt["cost_usd"])
    return {
        "missing": missing,
        "providers": sorted(providers),
        "ids": ids,
        "cost": str(costs),
        "remote_tokens": report(steps, results)["actual_tokens"] if results else None,
        "remote": _scores(report(steps, results)["rows"], batch.cases[0])
        if not missing
        else {},
    }


def _success(scores: State) -> list[str]:
    return [v for v, s in scores.items() if s["read"] and s["patch"]]


def _decision(rounds: list[State]) -> State:
    paired = [r for r in rounds if r["local"] and r["remote"]]
    result: State = {
        "paired": len(paired),
        "recommendation": "insufficient",
        "formats": {},
    }
    if not paired:
        return result
    for side in ("local", "remote"):
        result["formats"][side] = sorted(
            set.intersection(*(set(_success(r[side])) for r in paired))
        )
    if len(paired) == 2:
        result["recommendation"] = next(
            (name for name in ("local", "remote") if result["formats"][name]), "neither"
        )
    elif any(not _success(paired[0][s]) for s in ("local", "remote")):
        result["recommendation"] = "stop_quality"
    return result


def _baseline(service: LanguageService, p: Comparison) -> list[State]:
    matrix = campaign.target(campaign.Campaign(model=p.local, goal="formats", budget=8))
    sources = campaign.evidence(service, matrix)
    matrix.screen = True
    sources.extend(campaign.evidence(service, matrix))
    archive = _archive(service.store.base, p.remote)
    rounds = []
    for case in CASES:
        batch = matrix.model_copy(update={"cases": [case]})
        src = next((s["id"] for s in sources if case in s["cases"]), None)
        snapshot = service.snapshot(src) if src else None
        rows = snapshot["report"]["rows"] if snapshot else []
        local_tokens = None
        if snapshot:
            steps = [s for s in snapshot["steps"] if s["case"] == case]
            local_tokens = report(
                steps, {s["id"]: snapshot["results"][s["id"]] for s in steps}
            )["actual_tokens"]
        other = batch.model_copy(update={"models": [p.remote]})
        rounds.append(
            dict(
                case=case,
                source=src,
                local=_scores(rows, case),
                local_tokens=local_tokens,
                local_digest=service.preview(batch)["digest"],
                **_remote(service.store.base, other, archive, p.remote_limit),
            )
        )

    return rounds


def _can_finalize(store: LabStore, p: Comparison, rounds: list[State]) -> bool:
    return not any(
        r.get("version") == VERSION
        and r["request"]["local"] == p.local
        and r["request"]["remote"] == p.remote
        and r["rounds"] == rounds
        for r in history(store, retained=True)
    )


def _over_limit(
    providers: set[str], ledger: State, paid: dict[str, int], tokens: int, cost: Decimal
) -> bool:
    return (
        len(providers) != 1
        or ledger["pending"]
        or ledger["blocked"]
        or ledger["usd"] >= ledger["max_usd"]
        or any(
            n + ledger["stages"][k] > ledger["stage_limits"][k] for k, n in paid.items()
        )
        or tokens + ledger["tokens"] > ledger["max_tokens"]
        or cost + Decimal(str(ledger["usd"])) > Decimal("0.10")
    )


def _needed(row: State) -> int:
    return (0 if row["local"] else 8) + len(row["missing"])


def _decision_stop(decision: State) -> str | None:
    if decision["recommendation"] != "insufficient":
        reason = decision["recommendation"] if decision["paired"] == 1 else "complete"
        return reason
    return None


def _count_paid(paid: dict[str, int], row: State) -> None:
    for step in row["missing"]:
        paid["B" if step["role"] == "B1" else "C"] += 1


def _allocate(store: LabStore, p: Comparison, rounds: list[State]) -> State:
    decision = _decision(rounds)
    ledger = path_budget.summary(store, "openrouter", p.remote)
    providers = {name for row in rounds for name in row["providers"]}
    calls = tokens = 0
    paid = dict.fromkeys(("B", "C"), 0)
    cost = Decimal(0)
    selected = []
    reason = _decision_stop(decision) or "ready"
    pending = rounds if reason == "ready" else []
    for row in pending:
        needed = _needed(row)
        if not needed:
            continue
        if calls + needed > p.calls:
            reason = "calls"
            break
        steps = [_step(store, s, p.remote_limit) for s in row["missing"]]
        if path_budget.used_tickets(store, p.remote, [s.ticket for s in steps]):
            reason = "receipt_missing"
            break
        offers = [remote_path.quote_step(s) for s in steps]
        providers.update(o["provider"] for o in offers)
        amount = sum(
            (
                Decimal(path_budget._cost("openrouter", o["estimated_usd"])) / 10**12
                for o in offers
            ),
            Decimal(0),
        )
        tokens += sum(o["tokens"] for o in offers)
        _count_paid(paid, row)
        if offers and _over_limit(providers, ledger, paid, tokens, cost + amount):
            reason = "route_or_limit"
            break
        if cost + amount > Decimal(p.usd):
            reason = "usd"
            break
        calls += needed
        cost += amount
        selected.append({"case": row["case"], "offers": offers})
    return _allocation_report(
        store,
        p,
        rounds,
        decision,
        selected,
        {"calls": calls, "maximum_usd": str(cost), "reason": reason},
    )


def _allocation_report(
    store: LabStore,
    p: Comparison,
    rounds: list[State],
    decision: State,
    selected: list[State],
    summary: State,
) -> State:
    data = {
        "version": VERSION,
        "request": p.model_dump(exclude={"digest"}),
        "rounds": rounds,
        "decision": decision,
        "selected": selected,
        **summary,
    }
    if not selected and decision["paired"]:
        data["can_finalize"] = _can_finalize(store, p, rounds)
    return dict(**data, digest=fingerprint(data))


async def _local(
    service: LanguageService,
    p: Consent,
    row: State,
    stop: asyncio.Event,
    request: Request,
) -> None:
    matrix = campaign.target(campaign.Campaign(model=p.local, goal="formats", budget=8))
    matrix.screen = True
    matrix.cases = [row["case"]]
    await run_local(
        service,
        matrix,
        row["local_digest"],
        fingerprint([p.digest, row["case"]]),
        stop,
        request,
    )


async def run_local(
    service: LanguageService,
    matrix: Matrix,
    digest: str,
    key: str,
    stop: asyncio.Event,
    request: Request,
) -> None:
    run = service.start(
        Start(**matrix.config(), digest=digest),
        key,
    )
    task = service.task
    if task:
        while not task.done():
            if stop.is_set() or await request.is_disconnected():
                service.stop(run["id"])
                break
            await asyncio.wait([task], timeout=0.25)
        await asyncio.shield(task)
    saved = service.snapshot(run["id"])
    if saved["status"] != "completed":
        raise LabError(saved["error"] or "campaign_stopped")


async def _execute(
    service: LanguageService,
    p: Consent,
    plan: State,
    request: Request,
    stop: asyncio.Event,
) -> State:
    store = service.store.base
    rows = {r["case"]: r for r in plan["rounds"]}
    used = 0
    current = plan["rounds"]
    for item in plan["selected"]:
        row = rows[item["case"]]
        if stop.is_set() or await request.is_disconnected():
            raise LabError("campaign_stopped")
        if not row["local"]:
            await _local(service, p, row, stop, request)
            used += 8
        for step, offer in zip(row["missing"], item["offers"], strict=True):
            if stop.is_set():
                raise LabError("campaign_stopped")
            call = _step(store, step, p.remote_limit)
            receipt = await remote_path.execute_step(
                request, store, stop, call, offer["approved_hash"]
            )
            _archive(
                store,
                p.remote,
                {
                    "ticket": call.ticket,
                    "receipt": receipt,
                    "receipt_digest": fingerprint(receipt),
                    "prompt": call.user,
                    "versions": versions(),
                    "offer": offer,
                    "approval": p.digest,
                    "created": time.time(),
                },
            )
            _result(step, receipt, call.max_tokens)
            used += 1
        current = _baseline(service, p)
        if _decision(current)["recommendation"] != "insufficient":
            break
    return {
        "rounds": current,
        "decision": _decision(current),
        "approval": plan["digest"],
        "spent_usd": str(
            sum(Decimal(r["cost"]) for r in current)
            - sum(Decimal(r["cost"]) for r in plan["rounds"])
        ),
        "used": used,
    }


async def compare(service: LanguageService, request: Request, p: Comparison) -> State:
    from contextlib import nullcontext

    from venom_core.api.operator_origin import require_operator_origin

    require_operator_origin(request, "openrouter_local_operator_required")
    state = request.app.state
    if getattr(state, "sal_remote_active", None) or service.active:
        raise LabError("campaign_busy")
    stop = asyncio.Event()
    state.sal_remote_active = ("r9", stop)
    try:
        rows = _baseline(service, p)
        needs_route = (
            any(r["missing"] for r in rows)
            and _decision(rows)["recommendation"] == "insufficient"
        )
        async with (
            remote_api._host().temporary_routes([p.remote])
            if needs_route
            else nullcontext()
        ):
            plan = _allocate(service.store.base, p, rows)
            if not isinstance(p, Consent):
                return plan
            if plan["digest"] != p.digest:
                raise LabError("language_plan_changed")
            if not plan["selected"] and not plan.get("can_finalize"):
                raise LabError("research_limit_reached")
            result = await _execute(service, p, plan, request, stop)
            result.update(
                local_name=next(
                    (
                        m.get("artifact") or p.local
                        for m in service.models()
                        if m["model_id"] == p.local
                    ),
                    p.local,
                ),
                versions=versions(),
                created=time.time(),
                version=VERSION,
                request=plan["request"],
                maximum_usd=plan["maximum_usd"],
                calls=plan["calls"],
            )
            history(service.store.base, result)
            return result
    except RemoteError as exc:
        raise LabError(str(exc)) from exc
    finally:
        state.sal_remote_active = None


def history(
    store: LabStore, result: State | None = None, *, retained: bool = False
) -> list[State]:
    """Reports expose only scores, sources, limits and billing, never messages."""
    store._access(OWNER, SAVE_ACTION if result else "language.read")
    with store._lock:
        db = store._connection()
        if result:
            encoded = json.dumps(result)
            with store._transaction(SAVE_ACTION, len(encoded.encode()) + 16384):
                db.execute(
                    "CREATE TABLE IF NOT EXISTS language_r9_reports "
                    "(owner TEXT, approval TEXT, body TEXT,"
                    " PRIMARY KEY(owner,approval))",
                )
                db.execute(
                    "INSERT INTO language_r9_reports VALUES (?,?,?)",
                    (OWNER, result["approval"], encoded),
                )
                db.execute(
                    "DELETE FROM language_r9_reports WHERE owner=? AND rowid NOT IN "
                    "(SELECT rowid FROM language_r9_reports WHERE owner=?"
                    " ORDER BY rowid DESC LIMIT ?)",
                    (OWNER, OWNER, store.limits.max_runs),
                )
            return []
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='language_r9_reports'"
        ).fetchone():
            return []
        return [
            json.loads(row[0])
            for row in db.execute(
                "SELECT body FROM language_r9_reports WHERE owner=?"
                " ORDER BY rowid DESC LIMIT ?",
                (OWNER, store.limits.max_runs if retained else 50),
            )
        ]
