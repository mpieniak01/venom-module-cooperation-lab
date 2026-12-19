"""Local operator interface for explicitly approved W1 runs through the host."""

import asyncio
import sqlite3
from collections.abc import Callable
from contextlib import nullcontext
from decimal import Decimal
from functools import partial
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from ..errors import LabError
from ..runner import OWNER
from .research import Research

Campaign = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
ModelId = Annotated[str, Field(min_length=1, max_length=256)]


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    models: list[ModelId] = Field(min_length=1, max_length=2)
    temporary: bool = Field(default=False, exclude=True)
    research: Research | None = None
    independent: bool = False
    reduced: bool = False
    discovery: bool = False
    b1_control: (
        Literal["plain", "example", "json_plain", "json_aligned", "tron_aligned"] | None
    ) = None
    sender_probe: (
        Literal[
            "queue_json",
            "queue_tron",
            "queue_toon",
            "cache_json",
            "cache_tron",
            "cache_toon",
        ]
        | None
    ) = None


class QuoteRequest(Preview):
    resume_campaign: Campaign | None = Field(default=None, exclude=True)


class Approval(Preview):
    replace_429: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    stage: Literal["pilot", "full", "series"]
    approved_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    max_requests: int = Field(ge=1, le=216)
    max_usd: str = Field(pattern=r"^[0-9]{1,12}(\.[0-9]{1,18})?$")


def _host() -> Any:
    try:
        from venom_core.services import openrouter_chat
    except ImportError as exc:
        raise LabError("openrouter_host_upgrade_required", 503) from exc

    if not all(
        callable(getattr(openrouter_chat, key, None))
        for key in ("quote_isolated", "execute_isolated")
    ):
        raise LabError("openrouter_host_upgrade_required", 503)
    return openrouter_chat


def _routes(host: Any, payload: Preview) -> Any:
    if not payload.temporary:
        return nullcontext()
    if not callable(getattr(host, "temporary_routes", None)):
        raise LabError("openrouter_host_upgrade_required", 503)
    return host.temporary_routes(payload.models)


def _check_storage(store: Any, campaign: str) -> None:
    directory = store.root / "language-remote"
    if directory.is_symlink():
        raise LabError("unsafe_storage", 503)

    if (
        directory.exists()
        and not (directory / campaign).exists()
        and sum(1 for _ in directory.iterdir()) >= store.limits.max_runs
    ):
        raise LabError("run_limit_reached")
    store._space(reserve=store.limits.run_bytes)


async def _execute(
    request: Request,
    store: Any,
    host: Any,
    stop: asyncio.Event,
    *,
    before_send: Callable[[], None] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    state = request.app.state
    if kwargs["model"].endswith(":free"):
        loop = asyncio.get_running_loop()
        delay = getattr(state, "sal_next_free", 0.0) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        state.sal_next_free = loop.time() + 3.2
    if stop.is_set() or await request.is_disconnected():
        raise host.IsolatedNotSent(409, "campaign_stopped")
    try:
        store._space(reserve=store.limits.run_bytes)
    except LabError as exc:
        raise host.IsolatedNotSent(507, exc.code) from exc
    if before_send is not None:
        before_send()
    result: dict[str, Any] = await host.execute_isolated(**kwargs)
    # Finish accounting for this call before honoring STOP or a disconnect.
    # The next dispatch checks disconnect before reserving. No cancellation
    # point may intervene between receipt delivery and durable settlement.
    return result


async def _run_stages(
    request: Request,
    campaign: str,
    payload: Approval,
    store: Any,
    host: Any,
    stop: asyncio.Event,
) -> dict[str, Any]:
    from .remote import run_campaign

    directory = store.root / "language-remote"
    execute = partial(_execute, request, store, host, stop)
    options = payload.model_dump(exclude={"temporary", "stage"})
    stages = ("pilot", "full") if payload.stage == "series" else (payload.stage,)
    for stage in stages:
        if stop.is_set() or await request.is_disconnected():
            raise LabError("campaign_stopped")
        report = await run_campaign(
            directory=directory,
            campaign_id=campaign,
            quote=host.quote_isolated,
            execute=execute,
            verify_limit=getattr(host, "verify_isolated_rate_limit", None),
            space=store._space,
            stop=stop.is_set,
            stage=stage,
            approve_series=payload.stage == "series",
            **options,
        )
        if report["status"] != "pilot_complete" or stop.is_set():
            break
    return report


class _Endpoints:
    def __init__(self, require_runner: Callable[[Request], Any]) -> None:
        self.require_runner = require_runner

    def context(self, request: Request) -> Any:
        from venom_core.api.operator_origin import require_operator_origin

        if not getattr(request.state, "w1_reader", False):
            require_operator_origin(request, "openrouter_local_operator_required")
        store = self.require_runner(request).store
        store._access(OWNER, "language.remote")
        store._safe_root()
        return store

    async def preview(self, request: Request, payload: QuoteRequest) -> dict[str, Any]:
        from .remote import RemoteError, plan_campaign, resume_quote

        store = self.context(request)
        if payload.resume_campaign:
            if not payload.temporary or not payload.reduced or payload.independent:
                raise LabError("campaign_not_resumable")
            if getattr(request.app.state, "sal_remote_active", None):
                raise LabError("campaign_busy")
        try:
            host = _host()
            async with _routes(host, payload):
                plan = await asyncio.to_thread(
                    plan_campaign,
                    quote=host.quote_isolated,
                    **payload.model_dump(),
                )
                if payload.resume_campaign:
                    return await asyncio.to_thread(
                        resume_quote,
                        store.root / "language-remote",
                        payload.resume_campaign,
                        plan,
                        getattr(host, "verify_isolated_rate_limit", None),
                    )
                if payload.temporary:
                    plan["max_usd"] = format(Decimal(plan["estimated_usd"]), "f")
                return plan
        except RemoteError as exc:
            if payload.resume_campaign:
                raise LabError(str(exc)) from exc
            raise LabError("invalid_campaign_plan", 422) from exc
        except (OSError, sqlite3.Error) as exc:
            raise LabError("campaign_storage_error", 503) from exc
        except ValueError as exc:
            raise LabError("invalid_campaign_plan", 422) from exc

    async def run(
        self, request: Request, campaign: Campaign, payload: Approval
    ) -> dict[str, Any]:
        from .remote import RemoteError

        store = self.context(request)

        _check_storage(store, campaign)
        host = _host()
        state = request.app.state
        if getattr(state, "sal_remote_active", None):
            raise LabError("campaign_busy")
        stop = asyncio.Event()

        state.sal_remote_active = (campaign, stop)
        try:
            async with _routes(host, payload):
                return await _run_stages(request, campaign, payload, store, host, stop)
        except RemoteError as exc:
            raise LabError(str(exc)) from exc
        except ValueError as exc:
            raise LabError("campaign_execution_failed", 502) from exc
        except (OSError, sqlite3.Error) as exc:
            raise LabError("campaign_storage_error", 503) from exc
        finally:
            state.sal_remote_active = None

    async def stop_run(self, request: Request, campaign: Campaign) -> dict[str, bool]:
        # Check filesystem access off-loop, then signal the event on its owning loop.
        await asyncio.to_thread(self.context, request)
        current = getattr(request.app.state, "sal_remote_active", None)
        if current is None or current[0] != campaign:
            raise LabError("campaign_not_active", 404)
        current[1].set()
        return {"stopping": True}

    def history(self, request: Request, response: Response) -> dict[str, Any]:
        from .remote import campaign_history

        store = self.context(request)
        response.headers["Cache-Control"] = "no-store"
        try:
            data = campaign_history(store.root / "language-remote")
            if getattr(request.state, "w1_reader", False) or getattr(
                request.app.state, "sal_remote_active", None
            ):
                for item in data["items"]:
                    item["resumable"] = False
            return data
        except OSError as exc:
            raise LabError("campaign_storage_error", 503) from exc

    def evidence(
        self, request: Request, campaign: Campaign, response: Response
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return self.read_campaign(request, campaign, True)

    def report(self, request: Request, campaign: Campaign) -> dict[str, Any]:
        return self.read_campaign(request, campaign, False)

    def read_campaign(
        self, request: Request, campaign: str, include_text: bool
    ) -> dict[str, Any]:
        from .remote import report_campaign

        store = self.context(request)
        try:
            data = report_campaign(
                directory=store.root / "language-remote",
                campaign_id=campaign,
                evidence=include_text,
            )
            if getattr(request.state, "w1_reader", False) or getattr(
                request.app.state, "sal_remote_active", None
            ):
                data["resumable"] = False
            return data
        except (ValueError, FileNotFoundError) as exc:
            raise LabError("campaign_not_found", 404) from exc
        except (OSError, sqlite3.Error) as exc:
            raise LabError("campaign_storage_error", 503) from exc


def register(router: APIRouter, require_runner: Callable[[Request], Any]) -> None:
    from .pilot_run import register_pilot

    endpoints = _Endpoints(require_runner)
    register_pilot(router, endpoints.context)
    prefix = "/language/openrouter"
    router.post(prefix + "/plans")(endpoints.preview)
    router.post(prefix + "/runs/{campaign}")(endpoints.run)
    router.post(prefix + "/runs/{campaign}/stop", status_code=202)(endpoints.stop_run)
    router.get(prefix + "/runs", name="w1_remote_history")(endpoints.history)
    router.get(prefix + "/runs/{campaign}/evidence", name="w1_remote_evidence")(
        endpoints.evidence
    )
    router.get(prefix + "/runs/{campaign}")(endpoints.report)
