"""Price R2d without reserving or executing. Host routes must already be scoped."""

from collections import Counter
from decimal import ROUND_CEILING, Decimal

from ..storage import LabStore
from . import l2, path_budget, read_probe, remote_path, split_probe
from .remote import Record, RemoteError, _digest, _usd, receipt_id

MODELS = ("qwen/qwen4-35b-a3b", "openai/gpt-oss-120b")
SEED = 20261224


def _steps(model: str, csv: bool) -> list[remote_path.Step]:
    keys = l2._keys(SEED)
    steps = []
    for n, key in enumerate(keys[:4]):
        for fmt in ("en", "kv") if n % 2 == 0 else ("kv", "en"):
            data = {"key": key, "variant": fmt, "role": "B", "channel": "reference"}
            prompt = l2.render(data, "") if n else read_probe.render(data, "")
            steps.append(
                remote_path.Step(model, "C" if n else "B", f"r2d-v1-{n}-{fmt}", prompt)
            )
    if csv:
        data = {"key": keys[4], "variant": "csv", "task": "route_only"}
        steps.append(
            remote_path.Step(model, "D", "r2d-v1-csv", split_probe.render(data, ""))
        )
    return steps


def next_action(passed: list[bool], *, csv: bool = False) -> str:
    """Only grade complete, settled answers. Infrastructure errors always stop."""
    if len(passed) > 8 + int(csv) or any(type(v) is not bool for v in passed):
        raise RemoteError("invalid_pilot_evidence")
    if len(passed) >= 2 and not all(passed[:2]):
        return "stop_read"
    if any(not any(passed[i - 2 : i]) for i in range(4, len(passed) + 1, 2)):
        return "stop_both_failed"
    if len(passed) % 2 and len(passed) < 8:
        return "finish_pair"
    if not passed:
        return "read"
    if len(passed) < 8:
        return "combined"
    return "diagnose_csv" if csv and len(passed) == 8 else "complete"


def quote(
    model: str,
    store: LabStore | None = None,
    *,
    csv: bool = False,
    evidence: list[Record] | None = None,
) -> Record:
    """Non-binding preview. Requote and check actual shared budget before dispatch."""
    if model not in MODELS:
        raise RemoteError("invalid_pilot_model")
    prefix = evidence or []
    if prefix and not review(model, prefix)["next_ticket"]:
        raise RemoteError("pilot_already_stopped")
    steps = _steps(model, csv)[len(prefix) :]
    if store and path_budget.used_tickets(store, model, [s.ticket for s in steps]):
        raise RemoteError("path_ticket_used")
    offers = [
        dict(ticket=s.ticket, stage=s.stage, **remote_path.quote_step(s)) for s in steps
    ]
    if len({o["provider"] for o in offers + prefix}) != 1:
        raise RemoteError("unstable_route")
    amounts = [
        _usd(o["estimated_usd"]).quantize(Decimal("1e-12"), rounding=ROUND_CEILING)
        for o in offers
    ]
    maximum = sum(amounts, Decimal(0))
    tokens = sum(o["tokens"] for o in offers)
    if maximum > Decimal("0.10"):
        raise RemoteError("pilot_budget_exhausted")
    if store is not None:
        budget = path_budget.summary(store, "openrouter", model)
        counts = Counter(s.stage for s in steps)
        if (
            budget["pending"]
            or budget["blocked"]
            or budget["usd"] >= budget["max_usd"]
            or _usd(str(budget["usd"])) + maximum > Decimal("0.10")
            or tokens + budget["tokens"] > budget["max_tokens"]
            or any(
                budget["stages"][k] + v > budget["stage_limits"][k]
                for k, v in counts.items()
            )
        ):
            raise RemoteError("pilot_budget_exhausted")
    result = {
        "model": model,
        "provider": offers[0]["provider"],
        "seed": SEED,
        "offers": offers,
        "calls": len(offers),
        "read_usd": str(sum(amounts[: max(0, 2 - len(prefix))])),
        "maximum_usd": str(maximum),
        "max_tokens": tokens,
        "budget_checked": store is not None,
        "retries": 0,
        "csv": csv,
    }
    if prefix:
        result["prefix_digest"] = _digest(prefix)
    return dict(result, digest=_digest(result))


def review(model: str, evidence: list[Record]) -> Record:
    """Replay ordered, settled R2d receipts. Return only the next permitted ticket."""
    if model not in MODELS:
        raise RemoteError("invalid_pilot_model")
    steps = _steps(model, False)
    keys = l2._keys(SEED)
    passed: list[bool] = []
    grades = []
    provider = None
    for i, receipt in enumerate(evidence):
        if next_action(passed) in {"stop_read", "stop_both_failed", "complete"}:
            raise RemoteError("pilot_already_stopped")
        step = steps[i]
        provider = provider or receipt.get("provider")
        if (
            receipt.get("model") != model
            or not provider
            or receipt.get("provider") != provider
            or receipt.get("receipt_id") != receipt_id(model, step.ticket)
            or receipt.get("error")
            or not receipt.get("text")
        ):
            raise RemoteError("invalid_pilot_evidence")
        case = {
            "key": keys[i // 2],
            "variant": step.ticket.rsplit("-", 1)[1],
            "role": "B",
            "channel": "reference",
        }
        grade = (read_probe if i < 2 else l2).score(case, receipt)
        grades.append(dict(ticket=step.ticket, **grade))
        passed.append(grade["passed"])
    action = next_action(passed)
    ticket = (
        None
        if action in {"stop_read", "stop_both_failed", "complete"}
        else steps[len(passed)].ticket
    )
    return {"action": action, "next_ticket": ticket, "grades": grades}
