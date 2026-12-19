"""R12. Replay independent answers to identical prompts, without generation."""

from decimal import Decimal

from ..errors import LabError
from ..storage import LabStore
from . import campaign, comparison, cross, path_budget
from .evidence import versions
from .remote import _usd
from .reports import local_issue, original_score
from .service import fingerprint
from .store import LanguageStore, State


def _kind(score: State) -> str:
    if score["passed"]:
        return "pass"
    if score["issue"] == "invalid_response_format":
        return "format"
    return "technical" if score["issue"] else "semantic"


def _local(state: State, model: str, step: State, prompt: str) -> State:
    local = next(
        s
        for s in state["steps"]
        if s["case"] == step["case"]
        and s["model"] == model
        and s["variant"] == step["variant"]
        and s["role"] == step["role"]
    )
    result = state["results"][local["id"]]
    digest = fingerprint(prompt)
    score = original_score(local, result)
    limit = state["parameters"]["max_new_tokens"]
    if (
        state["versions"] != versions()
        or result["prompt_sha256"] != digest
        or state["instructions"][digest] != prompt
        or score != result["original"]
        or local_issue(local, result, limit) != result["error"]
    ):
        raise LabError("language_plan_changed")
    return {
        "model": state["identities"][model]["artifact"],
        "limit": limit,
        "kind": _kind(score),
        "id": state["id"] + "/" + local["id"],
        "values": score.get("values"),
    }


def _round(store: LabStore, request: State, row: State, archive: State) -> list[State]:
    local = request["local"]
    model = request["remote"]
    limit = request.get("remote_limit", 192)
    state = LanguageStore(store).get(row["source"])
    matrix = campaign.target(campaign.Campaign(model=model, goal="formats", budget=8))
    matrix.screen = True
    matrix.cases = [row["case"]]
    checked = comparison._remote(store, matrix, archive, limit)
    if (
        checked["missing"]
        or checked["ids"] != row["ids"]
        or checked["remote"] != row["remote"]
    ):
        raise LabError("language_plan_changed")
    items = []
    for step in matrix.steps():
        call = comparison._step(store, step, limit)
        receipt = archive[call.ticket]["receipt"]
        score = original_score(step, comparison._result(step, receipt, limit))
        items.append(
            {
                "case": step["case"],
                "variant": step["variant"],
                "role": step["role"],
                "prompt_digest": fingerprint(call.user),
                "local": _local(state, local, step, call.user),
                "target": {
                    "model": model,
                    "limit": limit,
                    "kind": _kind(score),
                    "id": receipt["receipt_id"],
                    "cost": receipt["cost_usd"],
                    "values": score.get("values"),
                },
            }
        )
    return items


def _pairs(items: list[State]) -> list[State]:
    candidates = {}
    for item in items:
        key = (item["local"]["id"], item["prompt_digest"], item["target"]["id"])
        candidates[key] = item
    pairs = list(candidates.values())
    first, second = cross.MODELS
    for a in candidates.values():
        if a["target"]["model"] != first:
            continue
        for b in candidates.values():
            if (
                b["target"]["model"] == second
                and a["prompt_digest"] == b["prompt_digest"]
                and a["local"]["id"] == b["local"]["id"]
            ):
                pairs.append(dict(b, local=a["target"]))
    return pairs


def _technical(store: LabStore) -> list[State]:
    rows = cross.fixtures()
    first, second = cross.MODELS
    saved = cross._saved(store, second, rows)
    items = []
    for row in rows:
        call = cross._call(first, row)
        hold = path_budget.reservation(store, first, call.ticket)
        if not hold or hold[0] != "rejected":
            continue
        target = saved.get(call.ticket)
        receipt = target["receipt"] if target else {}
        items.append(
            {
                "case": row["case"],
                "variant": "csv",
                "role": row["stage"],
                "prompt_digest": fingerprint(call.user),
                "local": {
                    "model": first,
                    "limit": call.max_tokens,
                    "kind": "technical",
                    "id": call.ticket,
                    "held": hold[1],
                },
                "target": {
                    "model": second,
                    "limit": call.max_tokens,
                    "id": receipt.get("receipt_id"),
                    "cost": receipt.get("cost_usd"),
                    "kind": "pass"
                    if target and target["score"]["passed"]
                    else "unresolved",
                },
            }
        )
    return items


def _summary(items: list[State]) -> list[State]:
    groups: dict[tuple, list[State]] = {}
    for item in items:
        a, b = item["local"], item["target"]
        key = (a["model"], b["model"], a["limit"], b["limit"], a["kind"])
        groups.setdefault(key, []).append(b)
    rows = []
    for (source, target, start, limit, kind), batch in sorted(groups.items()):
        matched = [b for b in batch if b["id"]]
        recovered = sum(b["kind"] == "pass" for b in matched)
        cost = sum((_usd(b["cost"]) for b in matched), Decimal(0))
        rows.append(
            {
                "source": source,
                "target": target,
                "source_limit": start,
                "limit": limit,
                "kind": kind,
                "errors": len(batch),
                "paired": len(matched),
                "recovered": recovered,
                "cost_usd": format(cost, "f"),
                "per_recovery_usd": f"{cost / recovered:.10f}" if recovered else None,
            }
        )
    return rows


def _cascade(errors: list[State], *, format_only: bool = False) -> list[State]:
    """Counterfactual only. Require a common local trial and both remote answers."""
    first, second = cross.MODELS
    direct = {
        (p["local"]["id"], p["prompt_digest"]): p["target"]
        for p in errors
        if p["target"]["model"] == second and p["target"]["limit"] == 768
    }
    simulated = []
    for p in errors:
        a = p["target"]
        b = direct.get((p["local"]["id"], p["prompt_digest"]))
        if a["model"] != first or a["limit"] != 192 or not b:
            continue
        if format_only and p["local"]["kind"] != "format":
            continue
        fallback = a["kind"] == "format" if format_only else a["kind"] != "pass"
        cost = _usd(a["cost"]) + (_usd(b["cost"]) if fallback else Decimal(0))
        simulated.append(
            dict(
                p,
                target={
                    "model": "Qwen (192) → GPT-OSS (768)",
                    "id": a["id"],
                    "limit": 768,
                    "kind": b["kind"] if fallback else a["kind"],
                    "cost": str(cost),
                },
            )
        )
    return _summary(simulated)


def analyze(store: LabStore) -> State:
    items: list[State] = []
    excluded = 0
    with store._lock:
        for report in comparison.history(store):
            if report.get("version") != comparison.VERSION:
                continue
            request = report["request"]
            archive = comparison._archive(store, request["remote"])
            for row in report["rounds"]:
                try:
                    items.extend(_round(store, request, row, archive))
                except (
                    LabError,
                    KeyError,
                    StopIteration,
                    TypeError,
                    ValueError,
                ):
                    excluded += 1
        errors = [p for p in _pairs(items) if p["local"]["kind"] != "pass"]
        errors.extend(_technical(store))
    result = {
        "version": "r12-v1",
        "rows": _summary(errors),
        "cascade": _cascade(errors),
        "format_only": _cascade(errors, format_only=True),
        "excluded": excluded,
        "evidence": errors,
    }
    return dict(result, digest=fingerprint(result))
