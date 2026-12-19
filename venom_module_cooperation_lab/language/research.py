"""Pre-registered W1 plans shared by local sessions and remote campaigns."""

from collections import Counter, defaultdict
from fractions import Fraction
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

LOCAL_SECONDS = 1800
Record = dict[str, Any]
Name = Annotated[str, Field(min_length=1, max_length=100)]


class Research(BaseModel):
    """One primary contrast, with no executable expressions supplied by clients."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    hypothesis: str = Field(min_length=1, max_length=500)
    baseline: Name
    candidate: Name
    direction: Literal["at_least", "at_most"]
    threshold_pp: float = Field(ge=-100, le=100, allow_inf_nan=False)
    min_cases: int = Field(ge=1)
    development_cases: list[Name] = Field(default_factory=list, max_length=256)
    excluded_cases: list[Name] = Field(default_factory=list, max_length=256)
    max_calls: int | None = Field(default=None, ge=1)


def _unit(row: Record) -> tuple[str, str, str]:
    receiver = row.get("receiver") or row["model"]
    return row["case"], receiver, row.get("sender") or receiver


def _validate_pairs(spec: Research, rows: list[Record], cases: list[str]) -> int:
    def units(variant: str) -> Counter[tuple[str, str, str]]:
        return Counter(
            _unit(r)
            for r in rows
            if r["case"] in cases
            and r["variant"] == variant
            and r["role"] == "B2"
            and r.get("last", "1") == "1"
        )

    base = units(spec.baseline)
    if (
        spec.baseline == spec.candidate
        or base != units(spec.candidate)
        or {key[0] for key in base} != set(cases)
    ):
        raise ValueError("unpaired_research_variants")
    return base.total()


def freeze(
    rows: list[Record],
    models: list[str],
    research: Record | None,
    *,
    policy: str,
    timeout_seconds: int | None = None,
) -> Record:
    cases = sorted({r["case"] for r in rows})
    stop = {
        "timeout_seconds": timeout_seconds,
        "manual": True,
        "policy": policy,
        "max_calls": len(rows),
    }
    protocol: Record = {
        "version": "w1-research-v1",
        "population": {"models": models.copy(), "cases": cases},
        "stop": stop,
    }
    if research is None:
        return {
            **protocol,
            "mode": "development",
            "hypothesis": None,
            "metric": "completed_without_issue_pct",
            "direction": "at_least",
            "threshold_pct": 100,
            "min_cases": len(cases),
            "development_cases": cases,
            "evaluation_cases": [],
            "excluded_cases": [],
        }
    spec = Research.model_validate(research)
    omitted = spec.development_cases + spec.excluded_cases
    evaluation = sorted(set(cases).difference(omitted))
    if (
        len(set(omitted)) != len(omitted)
        or not set(omitted).issubset(cases)
        or spec.min_cases > len(evaluation)
    ):
        raise ValueError("invalid_research_split")
    pairs = _validate_pairs(spec, rows, evaluation)
    if spec.max_calls is not None:
        if spec.max_calls > len(rows):
            raise ValueError("invalid_research_limit")
        stop["max_calls"] = spec.max_calls
    return {
        **protocol,
        **spec.model_dump(exclude={"max_calls"}),
        "mode": "comparison",
        "variable": "variant",
        "metric": "b2_delta_pp",
        "evaluation_cases": evaluation,
        "planned_pairs": pairs,
    }


def reached_limit(plan: Record, done: int) -> bool:
    protocol = plan.get("research")
    return bool(
        protocol
        and done < (plan["calls"] if "calls" in plan else plan["requests"])
        and done >= protocol["stop"]["max_calls"]
    )


def _delta(protocol: Record, rows: list[Record]) -> tuple[int, float | None]:
    base, candidate = protocol["baseline"], protocol["candidate"]
    units: dict[str, Counter[tuple[str, str, str]]] = {
        base: Counter(),
        candidate: Counter(),
    }
    differences: dict[str, int] = defaultdict(int)
    counts: Counter[str] = Counter()
    for row in rows:
        case, variant = row["case"], row["variant"]
        if (
            row.get("role", "B2") != "B2"
            or case not in protocol["evaluation_cases"]
            or variant not in units
        ):
            continue
        units[variant][_unit(row)] += 1
        if variant == candidate:
            counts[case] += 1
            differences[case] += int(row["passed"])
        else:
            differences[case] -= int(row["passed"])
    n = len(counts)
    if (
        units[base] != units[candidate]
        or counts.total() != protocol["planned_pairs"]
        or n != len(protocol["evaluation_cases"])
    ):
        return 0, None
    mean = sum(Fraction(differences[c], counts[c]) for c in counts) / n
    return n, float(100 * mean)


def outcome(
    protocol: Record, rows: list[Record], *, completed: bool, errors: int, done: int
) -> Record:
    """Descriptive criterion only. Never infer significance or count partial pairs."""
    value: float | None = None
    n = 0
    met = None
    if completed and done:
        if protocol["mode"] == "development":
            n = len(protocol["development_cases"])
            value = (done - errors) * 100 / done
            threshold = protocol["threshold_pct"]
        else:
            n, value = _delta(protocol, rows)
            threshold = protocol["threshold_pp"]
        if value is not None and n >= protocol["min_cases"]:
            met = (
                value >= threshold
                if protocol["direction"] == "at_least"
                else value <= threshold
            )
    return {
        "metric": protocol["metric"],
        "cases": n,
        "value": value,
        "criterion_met": met,
    }
