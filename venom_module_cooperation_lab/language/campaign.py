"""One approved local batch. No autonomous retries or provider selection."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..errors import LabError
from . import channel, laws, turing
from .cases import CASES
from .replay import replay
from .service import LanguageService, Matrix, Start, fingerprint
from .store import State
from .trials import trials


class Campaign(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model: str = Field(min_length=1, max_length=256)
    goal: Literal["formats", "exchange", "channel", "laws", "turing"]
    budget: int = Field(ge=1, le=120)


class Approval(Campaign):
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


def target(request: Campaign) -> Matrix:
    models = [request.model]
    if request.goal == "laws":
        return Matrix(
            models=models,
            cases=["laws01"],
            variants=laws.FORMATS,
            w2_profile="laws",
            w2_seed=20261225,
        )
    if request.goal == "turing":
        return Matrix(
            models=models,
            cases=["turing01"],
            variants=turing.FORMATS,
            w2_profile="turing",
            w2_seed=20261226,
        )
    if request.goal == "channel":
        return Matrix(
            models=models,
            cases=channel.CASES,
            variants=list(channel.FORMATS),
            w2_seed=20261224,
        )
    variants = (
        ["paired_map", "paired_toon", "paired_json"]
        if request.goal == "exchange"
        else ["bench_en", "bench_json", "bench_toon", "bench_csv"]
    )
    return Matrix(
        models=models,
        cases=[c for c in CASES if c.startswith("paired_")],
        variants=variants,
    )


def compatible(matrix: Matrix, config: State) -> bool:
    if matrix.w2_seed is not None:
        return config == matrix.config()
    cases = config.get("cases", [])
    return (
        bool(cases)
        and set(cases) <= set(matrix.cases)
        and config == {**matrix.config(), "cases": cases}
    )


def _incomplete(state: State, check: State, batch: Matrix, matrix: Matrix) -> bool:
    return (
        state["digest"] != check["digest"]
        or state["done"] != check["calls"]
        or state["steps"] != batch.steps(identities=check["identities"])
        or set(state["results"]) != {s["id"] for s in state["steps"]}
        or any(
            r.get("error")
            and not (matrix.screen and r["error"] == "invalid_response_format")
            for r in state["results"].values()
        )
    )


def evidence(
    service: LanguageService, matrix: Matrix, *, exact: bool = False
) -> list[State]:
    sources: list[State] = []
    covered: set[str] = set()
    for item in service.store.completed_for(matrix.models[0]):
        cfg = item["config"]
        if not compatible(matrix, cfg) or (exact and cfg != matrix.config()):
            continue
        if covered.intersection(cfg["cases"]):
            continue
        batch = Matrix(**cfg)
        check = service.preview(batch)
        state = service.store.get(item["id"])
        if _incomplete(state, check, batch, matrix):
            continue
        service._verify_evidence(state, check)
        try:
            audit = replay(trials(service.store.base, "local", item["id"]))
        except (ValueError, KeyError, TypeError) as exc:
            raise LabError("language_evidence_incomplete") from exc
        if audit["differences"] != 0:
            raise LabError("language_plan_changed")
        report = service.snapshot(item["id"])["report"]
        sources.append(
            {
                "id": item["id"],
                "cases": cfg["cases"],
                "calls": check["calls"],
                "digest": check["digest"],
                "report": {
                    k: v
                    for k, v in report.items()
                    if k
                    in (
                        "groups",
                        "channel",
                        "laws",
                        "turing",
                        "actual_tokens",
                        "outcome",
                    )
                },
            }
        )
        covered.update(cfg["cases"])
        if covered == set(matrix.cases):
            break
    return sources


def summary(plan_data: State, run: State | None = None) -> State:
    """Combine only completed, disjoint batches. No pooling of different tasks."""
    reports = [source["report"] for source in plan_data["sources"]]
    pending = plan_data["remaining"].copy()
    if run and run["status"] == "completed":
        reports.append(run["report"])
    elif plan_data["config"]:
        pending = plan_data["config"]["cases"] + pending
    groups: dict[str, State] = {}
    for report in reports:
        for group in report.get("groups", []):
            totals = groups.setdefault(
                group["variant"], {"passed": 0, "count": 0, "understood": 0}
            )
            for metric in totals:
                totals[metric] += group[metric]
    return {
        "pending": pending,
        "covered": len(plan_data["cases"]) - len(pending),
        "total": len(plan_data["cases"]),
        "groups": groups,
        "complete": not pending,
    }


def plan(service: LanguageService, request: Campaign) -> State:
    matrix = target(request)
    if request.goal == "turing" and not turing.available(service.store.base.root):
        raise LabError("dataset_not_found", 404)
    full = service.preview(matrix)
    sources = evidence(service, matrix)
    covered = {case for src in sources for case in src["cases"]}
    missing = [case for case in matrix.cases if case not in covered]
    indivisible = matrix.w2_seed is not None
    minimum = (
        full["calls"]
        if indivisible
        else len(matrix.model_copy(update={"cases": matrix.cases[:1]}).steps())
    )
    size = request.budget // minimum
    if indivisible:
        size = len(missing) if request.budget >= minimum else 0
    selected = missing[:size]
    batch = matrix.model_copy(update={"cases": selected})
    preview = service.preview(batch) if selected else {}
    calls = preview.get("calls", 0)
    if calls > request.budget:
        raise LabError("research_limit_reached")
    result = {
        "version": "local-campaign-v1",
        "request": request.model_dump(exclude={"digest"}),
        "target_digest": full["digest"],
        "sources": sources,
        "minimum": minimum,
        "cases": matrix.cases,
        "variants": matrix.variants,
        "remaining": missing[size:],
        "config": batch.config() if selected else None,
        "run_digest": preview.get("digest"),
        "calls": calls,
        "api_cost_usd": 0,
        "output_tokens_max": calls * matrix.max_new_tokens,
        "reused": sum(s["calls"] for s in sources),
    }
    result["baseline"] = summary(result)
    return {**result, "digest": fingerprint(result)}


def start(service: LanguageService, approval: Approval, key: str) -> State:
    previous = service.store.find(key, by_key=True)
    if previous:
        stored = previous.get("campaign", {})
        if stored.get("digest") != approval.digest or stored.get(
            "request"
        ) != approval.model_dump(exclude={"digest"}):
            raise LabError("idempotency_conflict")
        return service.snapshot(previous["id"])
    current = plan(service, approval)
    if current["digest"] != approval.digest:
        raise LabError("language_plan_changed")
    if not current["calls"]:
        raise LabError("research_limit_reached")
    return service.start(
        Start(**current["config"], digest=current["run_digest"]), key, campaign=current
    )
