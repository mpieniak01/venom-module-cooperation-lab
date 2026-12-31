"""SAL endpoints inherit LabRoute policy and errors."""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Path, Request, Response

from ..errors import LabError
from . import (
    boundary_audit,
    campaign,
    comparison,
    cross,
    escalation,
    studies,
    turing,
)
from . import (
    validation_pilot as pilot,
)
from .cases import CASES
from .protocol import VARIANTS
from .remote_api import register as register_remote
from .service import LanguageService, Matrix, Start
from .store import State
from .trials import review, serialize, trials

Version = Annotated[str, Path(pattern=r"^v1-[a-f0-9]{64}$")]
Artifact = Literal["report.md", "dataset.json"]
Source = Literal["local", "openrouter"]
TrialId = Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")]
RunId = Annotated[str, Path(pattern=r"^[a-zA-Z0-9_.-]{1,128}$")]
FORMATS = {
    "json": "application/json",
    "jsonl": "application/x-ndjson",
    "csv": "text/csv",
}


def _runs(
    router: APIRouter,
    service: Callable[[Request], LanguageService],
    refreshed: Callable[[Request], Any],
) -> None:
    @router.get("/language/runs/{rid}", name="w1_result")
    async def snapshot(request: Request, rid: str, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        data = service(request).snapshot(rid)
        if getattr(request.state, "w1_reader", False):
            public: State = {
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
            }
            for key in ("campaign", "campaign_report"):
                if key in data:
                    public[key] = data[key]
            public["identities"] = {
                mid: {"artifact": item.get("artifact", mid)}
                for mid, item in data["identities"].items()
            }
            return public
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


def _trials(router: APIRouter, archive_store: Callable[[Request, Source], Any]) -> None:
    @router.get("/language/trials/{source}/{rid}", name="w1_trials")
    def archive(
        request: Request,
        source: Source,
        rid: RunId,
        fmt: Literal["json", "jsonl", "csv"] | None = None,
    ) -> Response:
        items = trials(archive_store(request, source), source, rid)
        family = "w2" if items and "channel" in items[0]["step"] else "w1"
        headers = {"Cache-Control": "no-store"}
        if fmt:
            headers["Content-Disposition"] = (
                f'attachment; filename="{family}-{source}-{rid}.{fmt}"'
            )
        return Response(
            serialize(items, fmt or "json"),
            media_type=FORMATS[fmt or "json"],
            headers=headers,
        )

    @router.post("/language/trials/{source}/{rid}/{trial_id}/regrade", status_code=201)
    def regrade(
        request: Request,
        source: Source,
        rid: RunId,
        trial_id: TrialId,
        response: Response,
    ) -> State:
        response.headers["Cache-Control"] = "no-store"
        return review(archive_store(request, source), source, rid, trial_id)


def _datasets(router: APIRouter, require_runner: Callable[[Request], Any]) -> None:
    @router.get("/language/profiles", name="w1_profiles")
    def profiles(request: Request, response: Response) -> State:
        from .profiles import collect

        response.headers["Cache-Control"] = "no-store"
        return collect(require_runner(request).store)

    @router.get("/language/datasets", name="r7_datasets")
    def version_list(request: Request, response: Response) -> State:
        from .dataset_registry import inventory

        response.headers["Cache-Control"] = "no-store"
        return inventory(require_runner(request).store.root)

    @router.get("/language/datasets/{version}/{artifact}", name="r7_frozen_export")
    def frozen_export(
        request: Request, version: Version, artifact: Artifact
    ) -> Response:
        from .dataset_registry import verified

        bundle = verified(require_runner(request).store.root, version)
        return attachment(bundle, artifact)

    @router.get("/language/profiles/{artifact}", name="r7_export")
    def export_profiles(request: Request, artifact: Artifact) -> Response:
        from . import snapshots
        from .profiles import collect

        bundle = snapshots.freeze(collect(require_runner(request).store))
        return attachment(bundle, artifact)

    def attachment(bundle: State, artifact: Artifact) -> Response:
        from . import snapshots

        digest = bundle["manifest"]["sha256"]
        report = artifact == "report.md"
        filename = f"r7-{digest[:16]}-{artifact}"
        return Response(
            snapshots.markdown(bundle) if report else snapshots.encode(bundle),
            media_type="text/markdown" if report else "application/json",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Dataset-SHA256": digest,
                "X-Content-Type-Options": "nosniff",
            },
        )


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

    def archive_store(request: Request, source: Source) -> Any:
        if source == "openrouter" and not getattr(request.state, "w1_reader", False):
            from venom_core.api.operator_origin import require_operator_origin

            require_operator_origin(request, "openrouter_local_operator_required")
        return require_runner(request).store

    _trials(router, archive_store)
    _datasets(router, require_runner)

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
                "comparisons": True,
                "ready": False,
                "models": [],
                "runs": value.store.history(with_names=True),
                "cases": [],
                "variants": [],
            }
        value = await refreshed(request)
        return {
            "models": value.models(),
            "campaigns": True,
            "comparisons": True,
            "w2_smoke": True,
            "r3_laws": True,
            "r5_live": True,
            "r4_turing": turing.available(value.store.base.root),
            "variants": VARIANTS,
            "max_new_tokens": [192, 768],
            "single_field": True,
            "cases": [{"id": k, "title": c.title} for k, c in CASES.items()],
            "runs": value.store.history(),
            "ready": not value.active
            and not value.closed
            and value.runner.admission.snapshot()["status"] == "available",
        }

    @router.get("/language/boundary", name="w1_boundary")
    def boundary(request: Request, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        return boundary_audit.audit(
            comparison.history(archive_store(request, "local"), retained=True)
        )

    @router.get("/language/order", name="w1_order")
    def order_latest(request: Request, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        return pilot.latest(archive_store(request, "local"), version=pilot.ORDER)

    @router.post("/language/order/plan")
    async def order_plan(request: Request, payload: pilot.Selection) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.ORDER
        )

    @router.post("/language/order/start")
    async def order_start(request: Request, payload: pilot.Approval) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.ORDER
        )

    @router.get("/language/pool", name="w1_pool")
    def pool_latest(request: Request, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        return pilot.latest(archive_store(request, "local"), version=pilot.POOL)

    @router.post("/language/pool/plan")
    async def pool_plan(request: Request, payload: pilot.Selection) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.POOL
        )

    @router.post("/language/pool/start")
    async def pool_start(request: Request, payload: pilot.Approval) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.POOL
        )

    @router.get("/language/probe", name="w1_probe")
    def probe_latest(request: Request, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        return pilot.latest(archive_store(request, "local"), version=pilot.PROBE)

    @router.post("/language/probe/plan")
    async def probe_plan(request: Request, payload: pilot.Selection) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.PROBE
        )

    @router.post("/language/probe/start")
    async def probe_start(request: Request, payload: pilot.Approval) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.PROBE
        )

    @router.get("/language/search", name="w1_search")
    def search_latest(request: Request, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        return pilot.latest(archive_store(request, "local"), version=pilot.SEARCH)

    @router.post("/language/search/plan")
    async def search_plan(request: Request, payload: pilot.Selection) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.SEARCH
        )

    @router.post("/language/search/start")
    async def search_start(request: Request, payload: pilot.Approval) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.SEARCH
        )

    @router.get("/language/direct", name="w1_direct")
    def direct_latest(request: Request, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        return pilot.latest(archive_store(request, "local"), version=pilot.DIRECT)

    @router.post("/language/direct/plan")
    async def direct_plan(request: Request, payload: pilot.Selection) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.DIRECT
        )

    @router.post("/language/direct/start")
    async def direct_start(request: Request, payload: pilot.Approval) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.DIRECT
        )

    @router.get("/language/routing", name="w1_routing")
    def routing_latest(request: Request, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        return pilot.latest(archive_store(request, "openrouter"), version=pilot.ROUTING)

    @router.post("/language/routing/plan")
    async def routing_plan(request: Request, payload: pilot.Selection) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.ROUTING
        )

    @router.post("/language/routing/start")
    async def routing_start(request: Request, payload: pilot.Approval) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.ROUTING
        )

    @router.get("/language/coding", name="w1_coding")
    def coding_latest(request: Request, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        return pilot.latest(
            archive_store(request, "openrouter"), version=pilot.coding.VERSION
        )

    @router.post("/language/coding/plan")
    async def coding_plan(request: Request, payload: pilot.Selection) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.coding.VERSION
        )

    @router.post("/language/coding/start")
    async def coding_start(request: Request, payload: pilot.Approval) -> State:
        return await pilot.run(
            await refreshed(request), request, payload, version=pilot.coding.VERSION
        )

    @router.get("/language/validation", name="w1_validation")
    def validation_latest(request: Request, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        return pilot.latest(archive_store(request, "openrouter"))

    @router.post("/language/validation/plan")
    async def validation_plan(request: Request, payload: pilot.Selection) -> State:
        return await pilot.run(await refreshed(request), request, payload)

    @router.post("/language/validation/start")
    async def validation_start(request: Request, payload: pilot.Approval) -> State:
        return await pilot.run(await refreshed(request), request, payload)

    @router.get("/language/escalation", name="w1_escalation")
    def escalation_report(request: Request, response: Response) -> State:
        response.headers["Cache-Control"] = "no-store"
        return escalation.analyze(archive_store(request, "openrouter"))

    @router.get("/language/comparisons", name="w1_comparisons")
    def comparisons(request: Request, response: Response) -> list[State]:
        response.headers["Cache-Control"] = "no-store"
        return [
            r
            for r in comparison.history(archive_store(request, "openrouter"))
            if r.get("version") != pilot.VERSION
        ]

    @router.post("/language/cross/plan")
    async def cross_plan(request: Request) -> State:
        return await cross.run(service(request), request)

    @router.post("/language/cross/start")
    async def cross_start(request: Request, payload: cross.Approval) -> State:
        return await cross.run(service(request), request, payload)

    @router.post("/language/studies/plan")
    async def study_plan(request: Request, payload: studies.Study) -> State:
        return await studies.compare(await refreshed(request), request, payload)

    @router.post("/language/studies/start")
    async def study_start(request: Request, payload: studies.Approval) -> State:
        return await studies.compare(await refreshed(request), request, payload)

    @router.post("/language/comparisons/plan")
    async def compare_plan(request: Request, payload: comparison.Comparison) -> State:
        return await comparison.compare(await refreshed(request), request, payload)

    @router.post("/language/comparisons/start")
    async def compare_start(request: Request, payload: comparison.Consent) -> State:
        return await comparison.compare(await refreshed(request), request, payload)

    @router.post("/language/campaigns/plan")
    async def campaign_plan(request: Request, payload: campaign.Campaign) -> State:
        return campaign.plan(await refreshed(request), payload)

    @router.post("/language/campaigns/start", status_code=202)
    async def campaign_start(
        request: Request,
        payload: campaign.Approval,
        idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
    ) -> State:
        return campaign.start(await refreshed(request), payload, idempotency_key)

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

    _runs(router, service, refreshed)
