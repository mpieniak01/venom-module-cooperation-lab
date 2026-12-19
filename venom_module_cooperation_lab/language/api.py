"""SAL endpoints inherit LabRoute policy and errors."""

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, Response

from ..errors import LabError
from .cases import CASES
from .protocol import VARIANTS
from .remote_api import register as register_remote
from .service import LanguageService, Matrix, Start
from .store import State


def register(router: APIRouter, require_runner: Callable[[Request], Any]) -> None:
    register_remote(router, require_runner)

    def service(request: Request) -> LanguageService:
        runner = require_runner(request)
        value = getattr(request.app.state, "cooperation_lab_language", None)
        if value is None:
            value = LanguageService(runner)
            request.app.state.cooperation_lab_language = value
        return value

    async def refreshed(request: Request) -> LanguageService:
        value = service(request)
        if value.runner.catalog_service is not None:
            await value.runner.catalog_service.refresh()
        return value

    @router.get("/language/hypotheses", name="w1_hypotheses")
    def hypotheses(request: Request, response: Response) -> State:
        from .hypotheses import collect

        response.headers["Cache-Control"] = "no-store"
        return collect(require_runner(request).store)

    @router.get("/language/capabilities", name="w1_history")
    async def capabilities(request: Request, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        if getattr(request.state, "w1_reader", False):
            value = service(request)
            return {
                "read_only": True,
                "ready": False,
                "models": [],
                "runs": value.store.history(with_names=True),
                "cases": [],
                "variants": [],
            }
        value = await refreshed(request)
        return {
            "models": value.models(),
            "variants": VARIANTS,
            "max_new_tokens": [192, 768],
            "single_field": True,
            "cases": [{"id": k, "title": c.title} for k, c in CASES.items()],
            "runs": value.store.history(),
            "ready": not value.active
            and not value.closed
            and value.runner.admission.snapshot()["status"] == "available",
        }

    @router.post("/language/plans")
    async def preview(request: Request, payload: Matrix) -> State:
        return (await refreshed(request)).preview(payload)

    @router.post("/language/runs", status_code=202)
    async def start(
        request: Request,
        payload: Start,
        idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
    ) -> State:
        return (await refreshed(request)).start(payload, idempotency_key)

    @router.get("/language/runs/{rid}", name="w1_result")
    async def snapshot(request: Request, rid: str, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        data = service(request).snapshot(rid)
        if getattr(request.state, "w1_reader", False):
            return {
                key: data[key]
                for key in (
                    "id",
                    "status",
                    "config",
                    "created",
                    "done",
                    "calls",
                    "report",
                    "error",
                    "results",
                )
            } | {
                "identities": {
                    mid: {"artifact": item.get("artifact", mid)}
                    for mid, item in data["identities"].items()
                }
            }
        return data

    @router.post("/language/runs/{rid}/stop", status_code=202)
    async def stop(request: Request, rid: str) -> State:
        return service(request).stop(rid)

    @router.post("/language/runs/{rid}/resume", status_code=202)
    async def resume(request: Request, rid: str) -> State:
        return (await refreshed(request)).resume(rid)

    @router.post("/language/runs/{rid}/recover")
    async def recover(request: Request, rid: str) -> State:
        return await service(request).recover_quiescent(rid)

    @router.delete("/language/runs/{rid}")
    async def delete(request: Request, rid: str) -> dict[str, bool]:
        value = service(request)
        if value.runner.admission.snapshot().get("run_id") == "language-" + rid:
            raise LabError("runtime_busy", 409)
        value.store.delete(rid)
        return {"deleted": True}
