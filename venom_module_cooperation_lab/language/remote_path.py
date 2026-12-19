"""One explicitly approved R2b step. No endpoint, implicit retry or W1 changes."""

import asyncio
import json
from dataclasses import asdict, dataclass

from fastapi import Request

from ..errors import LabError
from ..storage import LabStore
from . import path_budget, remote_api
from .remote import Record, RemoteError, _digest, _usd
from .reports import response_issue


@dataclass(frozen=True)
class Step:
    model: str
    stage: str
    ticket: str
    user: str
    max_tokens: int = 768

    def request(self) -> Record:
        return {
            "model": self.model,
            "user": self.user,
            "max_tokens": self.max_tokens,
            "temperature": 0.0,
        }


def quote_step(step: Step) -> Record:
    # Same upper bound as the host for one isolated user message.
    if (
        step.stage not in ("B", "C", "D")
        or not step.ticket
        or type(step.max_tokens) is not int
        or step.max_tokens <= 0
        or len(step.user.encode()) + 384 + step.max_tokens > 8192
    ):
        raise RemoteError("invalid_path_step")
    route = remote_api._host().quote_isolated(**step.request())
    if not route.get("provider") or not route.get("quote_hash"):
        raise RemoteError("unstable_route")
    offer = {
        "provider": route["provider"],
        "quote_hash": route["quote_hash"],
        "tokens": len(step.user.encode()) + 384 + step.max_tokens,
        "estimated_usd": str(_usd(route.get("estimated_usd"))),
    }
    return dict(**offer, approved_hash=_digest(["r2b-v1", asdict(step), offer]))


def _settle(
    store: LabStore, step: Step, receipt: Record, request_id: str, provider: str
) -> None:
    usage = receipt.get("usage") or {}
    inputs, outputs = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if (
        receipt.get("receipt_id") != request_id
        or receipt.get("model") != step.model
        or receipt.get("provider") != provider
        or not receipt.get("confirmed_model")
        or not receipt.get("confirmed_provider")
        or type(inputs) is not int
        or inputs <= 0
        or type(outputs) is not int
        or outputs < 0
        or usage.get("total_tokens", inputs + outputs) != inputs + outputs
    ):
        raise RemoteError("invalid_execution_receipt")
    cost = _usd(receipt.get("cost_usd", ""))
    issue = response_issue(
        receipt.get("text") or "",
        receipt.get("finish_reason"),
        outputs,
        step.max_tokens,
        inputs,
    )
    path_budget.settle(
        store,
        "openrouter",
        step.model,
        step.ticket,
        inputs + outputs,
        cost,
        rejected_evidence=json.dumps(
            {"issue": issue, "receipt": receipt, "prompt": step.user},
            ensure_ascii=False,
        )
        if issue
        else None,
    )
    if issue:
        raise RemoteError(issue)


async def execute_step(
    request: Request,
    store: LabStore,
    stop: asyncio.Event,
    step: Step,
    approved_hash: str,
) -> Record:
    """Reserve after throttling, immediately before dispatch."""
    host = remote_api._host()
    offer = quote_step(step)
    if offer["approved_hash"] != approved_hash:
        raise LabError("language_plan_changed")
    rid = _digest(["r2b-v1", step.model, step.ticket])[:32]

    reserved = False

    def reserve() -> None:
        nonlocal reserved
        path_budget.reserve(
            store,
            "openrouter",
            step.model,
            step.stage,
            step.ticket,
            offer["tokens"],
            offer["estimated_usd"],
        )
        reserved = True

    # Any ambiguous transport error (including HTTP 429) retains the hold.
    # A confirmed preflight rejection consumes an attempt but no billed resources.
    try:
        receipt = await remote_api._execute(
            request,
            store,
            host,
            stop,
            before_send=reserve,
            **step.request(),
            request_id=rid,
            campaign_id="r2b-" + approved_hash,
            quote_hash=offer["quote_hash"],
        )
    except Exception as exc:
        if getattr(exc, "openrouter_not_sent", False) and reserved:
            path_budget.settle(store, "openrouter", step.model, step.ticket, 0, 0)
        raise
    _settle(store, step, receipt, rid, offer["provider"])
    return receipt
