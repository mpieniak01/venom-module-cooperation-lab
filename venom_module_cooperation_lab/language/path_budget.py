"""Durable per-model R2b v1 limits, independent of individual run retention."""

from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any

from ..errors import LabError
from ..runner import OWNER
from ..storage import LabStore

_LIMITS = {
    "ollama": {"B": 14, "C": 30, "D": 30, "E": 120},
    "openrouter": {"B": 14, "C": 18, "D": 8, "E": 0},
}
_CONTEXT = 8192
_SCALE = 10**12
_USD_LIMIT = _SCALE // 10
_WRITE = "language.save"
_Money = Decimal | str | float | None


def _identifier(value: str) -> None:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 512
        or not value.isprintable()
        or " " in value
    ):
        raise LabError("invalid_path_identifier", 422)


def _cost(provider: str, value: _Money) -> int:
    if value is None and provider == "ollama":
        return 0
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise LabError("invalid_path_cost", 422) from exc
    if (
        not amount.is_finite()
        or not 0 <= amount <= 1000
        or (provider == "ollama" and amount)
    ):
        raise LabError("invalid_path_cost", 422)
    # Round up sub-picodollar reservations, never down.
    return int(amount.quantize(Decimal("1e-12"), rounding=ROUND_CEILING) * _SCALE)


def _scope(provider: str, model: str) -> tuple[str, str, str]:
    _identifier(model)
    if provider not in _LIMITS:
        raise LabError("invalid_path_provider", 422)
    return OWNER, provider, model


def _totals(base: LabStore, provider: str, model: str) -> dict[str, Any]:
    scope = _scope(provider, model)
    limits = _LIMITS[provider]
    calls = sum(limits.values())
    stages = dict.fromkeys(limits, 0)
    db = base._connection()
    pending = blocked = False
    tokens = cost = 0
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='language_budget_v1'"
    ).fetchone():
        for row in db.execute(
            "SELECT stage,tokens,cost,status FROM language_budget_v1 "
            "WHERE owner=? AND provider=? AND model=?",
            scope,
        ):
            stages[row["stage"]] += 1
            pending |= row["status"] == "pending"
            blocked |= row["status"] == "overrun"
            tokens += row["tokens"]
            cost += row["cost"]
    return {
        "calls": sum(stages.values()),
        "max_calls": calls,
        "stages": stages,
        "stage_limits": limits.copy(),
        "pending": pending,
        "blocked": blocked,
        "tokens": tokens,
        "max_tokens": calls * _CONTEXT,
        "usd": cost / _SCALE,
        "max_usd": 0.1 if provider == "openrouter" else 0,
        "cost_units": cost,
    }


def summary(base: LabStore, provider: str, model: str) -> dict[str, Any]:
    """Account for both settled usage and outstanding reservations."""
    with base._lock:
        base._access(OWNER, "language.read")
        result = _totals(base, provider, model)
        result.pop("cost_units")
        return result


def reserve(
    base: LabStore,
    provider: str,
    model: str,
    stage: str,
    ticket: str,
    tokens: int,
    usd: _Money = None,
) -> None:
    """Reserve before sending. A ticket is single use, including after restart."""
    scope = _scope(provider, model)
    _identifier(ticket)
    if (
        stage not in _LIMITS[provider]
        or type(tokens) is not int
        or not 1 <= tokens <= _CONTEXT
    ):
        raise LabError("invalid_path_reservation", 422)
    amount = _cost(provider, usd)
    base._access(OWNER, _WRITE)
    with base._lock, base._transaction(_WRITE, 16384):
        db = base._connection()
        db.execute(
            "CREATE TABLE IF NOT EXISTS language_budget_v1 ("
            "owner TEXT,provider TEXT,model TEXT,ticket TEXT,stage TEXT,"
            "tokens INTEGER,cost INTEGER,status TEXT,"
            "PRIMARY KEY(owner,provider,model,ticket))"
        )
        state = _totals(base, provider, model)
        if state["pending"]:
            raise LabError("path_budget_pending")
        if (
            state["blocked"]
            or state["calls"] >= state["max_calls"]
            or state["stages"][stage] >= state["stage_limits"][stage]
            or state["tokens"] + tokens > state["max_tokens"]
            or state["cost_units"] >= _USD_LIMIT
            or state["cost_units"] + amount > _USD_LIMIT
        ):
            raise LabError("path_budget_exhausted")
        saved = db.execute(
            "INSERT INTO language_budget_v1 VALUES (?,?,?,?,?,?,?,'pending') "
            "ON CONFLICT DO NOTHING",
            (*scope, ticket, stage, tokens, amount),
        )
        if not saved.rowcount:
            raise LabError("path_ticket_used")


def settle(
    base: LabStore,
    provider: str,
    model: str,
    ticket: str,
    tokens: int,
    usd: _Money = None,
    *,
    rejected_evidence: str | None = None,
) -> None:
    """Replace a reservation with measured usage. Unknown usage stays pending."""
    scope = _scope(provider, model)
    _identifier(ticket)
    if type(tokens) is not int or not 0 <= tokens <= 2**31:
        raise LabError("invalid_path_usage", 422)
    amount = _cost(provider, usd)
    base._access(OWNER, _WRITE)
    with base._lock, base._transaction(_WRITE, reclaim=True):
        if not _totals(base, provider, model)["pending"]:
            raise LabError("path_ticket_missing")
        db = base._connection()
        key = (*scope, ticket)
        row = db.execute(
            "SELECT tokens,cost FROM language_budget_v1 "
            "WHERE owner=? AND provider=? AND model=? AND ticket=? "
            "AND status='pending'",
            key,
        ).fetchone()
        if row is None:
            raise LabError("path_ticket_missing")
        if rejected_evidence is not None:
            db.execute(
                "CREATE TABLE IF NOT EXISTS language_rejected_v1 "
                "(owner TEXT,provider TEXT,model TEXT,ticket TEXT,evidence TEXT,"
                "PRIMARY KEY(owner,provider,model,ticket))"
            )
            db.execute(
                "INSERT INTO language_rejected_v1 VALUES (?,?,?,?,?)",
                (*key, rejected_evidence),
            )
        overrun = tokens > row["tokens"] or amount > row["cost"]
        db.execute(
            "UPDATE language_budget_v1 SET tokens=?,cost=?,status=? "
            "WHERE owner=? AND provider=? AND model=? AND ticket=?",
            (tokens, amount, "overrun" if overrun else "settled", *key),
        )
    if overrun:
        raise LabError("path_budget_overrun")


def used_tickets(
    base: LabStore, model: str, tickets: list[str], *, provider: str = "openrouter"
) -> bool:
    """Reject plans that would resend a reserved call without a reusable receipt."""
    if not tickets:
        return False
    scope = _scope(provider, model)
    with base._lock:
        base._access(OWNER, "language.read")
        db = base._connection()
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='language_budget_v1'"
        ).fetchone():
            return False
        return any(
            db.execute(
                "SELECT 1 FROM language_budget_v1 WHERE owner=? AND provider=? "
                "AND model=? AND ticket=?",
                (*scope, ticket),
            ).fetchone()
            for ticket in tickets
        )


def reservation(base: LabStore, model: str, ticket: str) -> tuple[str, str] | None:
    with base._lock:
        if not used_tickets(base, model, [ticket]):
            return None
        row = (
            base._connection()
            .execute(
                "SELECT status,cost FROM language_budget_v1 "
                "WHERE owner=? AND provider=? AND model=? AND ticket=?",
                (*_scope("openrouter", model), ticket),
            )
            .fetchone()
        )
        return row["status"], str(Decimal(row["cost"]) / _SCALE)


def retain_rejection(base: LabStore, model: str, ticket: str, amount: str) -> None:
    """Keep the entire verified hold and single-use ticket in all totals."""
    base._access(OWNER, _WRITE)
    with base._lock, base._transaction(_WRITE, reclaim=True):
        changed = base._connection().execute(
            "UPDATE language_budget_v1 SET status='rejected' "
            "WHERE owner=? AND provider=? AND model=? AND ticket=? "
            "AND cost=? AND status='pending'",
            (*_scope("openrouter", model), ticket, _cost("openrouter", amount)),
        )
        if changed.rowcount != 1:
            raise LabError("receipt_missing")
