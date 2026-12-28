"""Offline recovery and selective context veto on the frozen detector cohort."""

import sys
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .contrastive_study import _EvidenceDecision, _method_summary, _veto_summary
from .foreground_roi import ForegroundQuery
from .identity import _rate
from .mask_study import (
    _group_report,
    _index_study_rows,
    _study_cli,
    _StudyRow,
    bounded_cohort,
)
from .paired_roi import ROILabel

Method = Literal["baseline", "recovered", "adaptive", "oracle"]
PRIMARY: tuple[Method, ...] = ("baseline", "recovered", "adaptive")
METHODS: tuple[Method, ...] = (*PRIMARY, "oracle")
StageCount = Annotated[int, Field(ge=0, le=5)]


class RecoveryDecision(_EvidenceDecision):
    method: Method
    recovery_attempts: StageCount
    mask_recovered: StageCount
    context_evaluated: bool

    @model_validator(mode="after")
    def check_stages(self) -> Self:
        if self.mask_recovered > self.recovery_attempts:
            raise ValueError("recovered masks exceed recovery attempts")
        if self.recovery_attempts and self.method in {"baseline", "oracle"}:
            raise ValueError("recovery requires a recovered or adaptive method")
        if self.context_evaluated and self.method in {"baseline", "recovered"}:
            raise ValueError("context requires an adaptive or oracle method")
        if (
            self.status == "supported"
            and self.method in {"adaptive", "oracle"}
            and not self.context_evaluated
        ):
            raise ValueError(
                "adaptive and oracle selections require context evaluation"
            )
        return self

    def validate_query(self, query: ForegroundQuery) -> None:
        super().validate_query(query)
        if (self.recovery_attempts or self.context_evaluated) and not bounded_cohort(
            query
        ):
            raise ValueError("recovery or context outside the bounded detector cohort")
        if self.recovery_attempts > 1 + len(query.candidates):
            raise ValueError("recovery attempts exceed detector region count")


def _validate_stages(methods: dict[str, RecoveryDecision]) -> None:
    recovered, adaptive = methods["recovered"], methods["adaptive"]
    if (recovered.recovery_attempts, recovered.mask_recovered) != (
        adaptive.recovery_attempts,
        adaptive.mask_recovered,
    ):
        raise ValueError("adaptive must reproduce the recovered mask counts")
    if adaptive.context_evaluated != (recovered.status == "supported"):
        raise ValueError("adaptive context must run only on a recovered proposal")
    if (
        adaptive.candidate_id is not None
        and adaptive.candidate_id != recovered.candidate_id
    ):
        raise ValueError("context veto cannot promote or change a recovered selection")


def _stage_summary(decisions: list[RecoveryDecision]) -> dict[str, object]:
    attempts = sum(item.recovery_attempts for item in decisions)
    masks = sum(item.mask_recovered for item in decisions)
    return {
        "recovery_attempts": attempts,
        "masks_recovered": masks,
        "mask_recovery_rate": _rate(masks, attempts),
        "recovery_queries": sum(item.recovery_attempts > 0 for item in decisions),
        "context_evaluations": sum(item.context_evaluated for item in decisions),
    }


def _summary(rows: list[_StudyRow[RecoveryDecision]]) -> dict[str, object]:
    methods = {}
    for method in METHODS:
        cohort = [row for row in rows if method in row.decisions]
        if cohort:
            methods[method] = {
                **_method_summary(cohort, method),
                **_stage_summary([row.decisions[method] for row in cohort]),
            }
    return {
        "queries": len(rows),
        "physical_identity_truth_available": any(row.physical_truth for row in rows),
        "methods": methods,
        "context_veto_comparison": _veto_summary(rows, "recovered", "adaptive"),
    }


def evaluate_recovery_study(
    queries: list[ForegroundQuery],
    decisions: list[RecoveryDecision],
    labels: list[ROILabel] | None = None,
) -> dict[str, object]:
    """Compare bounded mask recovery and adaptive context veto with paired metadata."""
    rows = _index_study_rows(
        queries,
        decisions,
        labels,
        methods_in_study=METHODS,
        primary=PRIMARY,
        validate_stages=_validate_stages,
    )
    return _group_report(rows, METHODS, _summary)


def main(argv: list[str] | None = None) -> int:
    return _study_cli(
        argv,
        description=__doc__,
        study="recovery",
        model=RecoveryDecision,
        evaluate=evaluate_recovery_study,
    )


if __name__ == "__main__":
    sys.exit(main())
