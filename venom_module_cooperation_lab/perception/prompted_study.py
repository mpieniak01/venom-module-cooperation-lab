"""Offline cross-camera study of independent bbox-prompted instance masks."""

import sys
from typing import Literal, Self

from pydantic import model_validator

from .foreground_roi import MAX_CANDIDATES, ForegroundQuery
from .identity import EvidenceStatus, _rate
from .mask_study import (
    _Decision,
    _index_study_rows,
    _Region,
    _same_stage,
    _study_cli,
    _study_report,
    _validate_truth_support,
    bounded_cohort,
)
from .paired_roi import ROILabel

PromptedMethod = Literal["baseline", "prompted", "selective", "oracle"]
PromptedSource = Literal[
    "unavailable", "instance_cheap", "instance_prompted", "generator_oracle"
]
PRIMARY: tuple[PromptedMethod, ...] = ("baseline", "prompted", "selective")
METHODS: tuple[PromptedMethod, ...] = (*PRIMARY, "oracle")


class PromptedRegion(_Region):
    mask_source: PromptedSource


class PromptedDecision(_Decision):
    method: PromptedMethod
    prompted_invoked: bool
    regions: tuple[PromptedRegion, ...]

    @model_validator(mode="after")
    def check_prompted_invocation(self) -> Self:
        if self.prompted_invoked and self.method not in {"prompted", "selective"}:
            raise ValueError("prompted stage can only run in prompted methods")
        return self

    def validate_query(self, query: ForegroundQuery) -> None:
        available = self._validate_cohort(query)
        bounded = bounded_cohort(query)
        if not bounded and (
            self.prompted_invoked
            or self.status == "supported"
            or any(region.mask_source != "unavailable" for region in self.regions)
        ):
            raise ValueError("mask work outside the detector work limit")
        if self.method == "prompted" and self.prompted_invoked != bounded:
            raise ValueError("prompted comparison must cover every eligible cohort")
        if self.method == "oracle" and query.data_kind != "synthetic":
            raise ValueError("this oracle is only valid for generated controls")
        self._validate_regions(query, available, self._expected_source())

    def _expected_source(self) -> PromptedSource:
        if self.method == "oracle":
            return "generator_oracle"
        return "instance_prompted" if self.prompted_invoked else "instance_cheap"


def should_escalate(
    status: EvidenceStatus, candidate_count: int, *, bounded: bool
) -> bool:
    """Frozen V14 metadata-only policy for requesting prompted mask evidence."""
    if not bounded or not 1 <= candidate_count <= MAX_CANDIDATES:
        return False
    return status == "supported" or (
        candidate_count <= 2
        and status in {"reference_unavailable", "candidate_unavailable"}
    )


def select_prompted(
    baseline: PromptedDecision, prompted: PromptedDecision
) -> PromptedDecision:
    """Reconstruct the selective decision using only observed stage outcomes."""
    if (
        baseline.method != "baseline"
        or prompted.method != "prompted"
        or baseline.query_id != prompted.query_id
    ):
        raise ValueError(
            "selective policy requires paired baseline and prompted stages"
        )
    if not should_escalate(
        baseline.status, len(baseline.regions) - 1, bounded=prompted.prompted_invoked
    ):
        return baseline.model_copy(update={"method": "selective"})

    status = prompted.status
    candidate_id = prompted.candidate_id
    if baseline.status == "supported" and candidate_id != baseline.candidate_id:
        status = "ambiguous" if status == "supported" else "insufficient_evidence"
        candidate_id = None
    return prompted.model_copy(
        update={
            "method": "selective",
            "status": status,
            "candidate_id": candidate_id,
            "elapsed_ms": baseline.elapsed_ms + prompted.elapsed_ms,
        }
    )


def _validate_stages(methods: dict[str, PromptedDecision]) -> None:
    baseline, prompted, selective = (
        methods["baseline"],
        methods["prompted"],
        methods["selective"],
    )
    if not prompted.prompted_invoked:
        _same_stage(prompted, baseline, baseline.elapsed_ms)
    expected = select_prompted(baseline, prompted)
    if selective.prompted_invoked != expected.prompted_invoked:
        raise ValueError("selective invocation disagrees with the frozen policy")
    _same_stage(selective, expected, expected.elapsed_ms)
    _validate_truth_support(methods.values())


def evaluate_prompted_study(
    queries: list[ForegroundQuery],
    decisions: list[PromptedDecision],
    labels: list[ROILabel] | None = None,
) -> dict[str, object]:
    """Evaluate validated paired metadata, excluding non-independent physical labels."""
    rows = _index_study_rows(
        queries,
        decisions,
        labels,
        methods_in_study=METHODS,
        primary=PRIMARY,
        validate_stages=_validate_stages,
    )
    report = _study_report(
        rows, METHODS, "prompted", lambda decision: decision.prompted_invoked
    )
    comparison = {}
    for split in sorted({row.query.split for row in rows}):
        cohort = [row for row in rows if row.query.split == split]
        always = sum(row.decisions["prompted"].prompted_invoked for row in cohort)
        selected = sum(row.decisions["selective"].prompted_invoked for row in cohort)
        comparison[split] = {
            "comparison_invocations": always,
            "selective_invocations": selected,
            "invocations_saved": always - selected,
            "relative_invocation_reduction": _rate(always - selected, always),
        }
    report["prompted_invocation_comparison"] = comparison
    return report


def main(argv: list[str] | None = None) -> int:
    return _study_cli(
        argv,
        description=__doc__,
        study="prompted",
        model=PromptedDecision,
        evaluate=evaluate_prompted_study,
    )


if __name__ == "__main__":
    sys.exit(main())
