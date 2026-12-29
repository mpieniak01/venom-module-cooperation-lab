"""Paired offline budgeted mask fallback and full-context veto study."""

import sys
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from . import Id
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

Method = Literal["baseline", "full_veto", "candidate_local", "candidate", "oracle"]
PRIMARY: tuple[Method, ...] = ("baseline", "full_veto", "candidate_local", "candidate")
METHODS: tuple[Method, ...] = (*PRIMARY, "oracle")
StageCount = Annotated[int, Field(ge=0, le=5)]


class BudgetedDecision(_EvidenceDecision):
    method: Method
    fallback_attempts: StageCount
    fallback_region_ids: Annotated[tuple[Id | None, ...], Field(max_length=5)] = ()
    mask_recovered: StageCount
    context_evaluated: bool

    @model_validator(mode="after")
    def check_stages(self) -> Self:
        if self.mask_recovered > self.fallback_attempts:
            raise ValueError("accepted fallback masks exceed attempts")
        if self.fallback_attempts and self.method not in {
            "candidate_local",
            "candidate",
        }:
            raise ValueError("fallback requires a budgeted method")
        if self.fallback_attempts != len(self.fallback_region_ids):
            raise ValueError("fallback region IDs must match attempt count")
        if len(set(self.fallback_region_ids)) != self.fallback_attempts:
            raise ValueError("fallback requires at most one attempt per region")
        if self.context_evaluated and self.method in {"baseline", "candidate_local"}:
            raise ValueError("local methods cannot evaluate context")
        if (
            self.status == "supported"
            and self.method in {"full_veto", "candidate", "oracle"}
            and not self.context_evaluated
        ):
            raise ValueError("context methods require context evaluation for selection")
        return self

    def validate_query(self, query: ForegroundQuery) -> None:
        super().validate_query(query)
        if (self.fallback_attempts or self.context_evaluated) and not bounded_cohort(
            query
        ):
            raise ValueError("work outside the bounded detector cohort")
        if self.fallback_attempts > 1 + len(query.candidates):
            raise ValueError("fallback attempts exceed detector region count")
        available_ids = {None, *(item.candidate_id for item in query.candidates)}
        if not set(self.fallback_region_ids) <= available_ids:
            raise ValueError("fallback region IDs outside query cohort")


def _validate_stages(methods: dict[str, BudgetedDecision]) -> None:
    local, candidate = methods["candidate_local"], methods["candidate"]
    if (local.fallback_attempts, local.mask_recovered) != (
        candidate.fallback_attempts,
        candidate.mask_recovered,
    ):
        raise ValueError("candidate must reproduce the local mask counts")
    if set(local.fallback_region_ids) != set(candidate.fallback_region_ids):
        raise ValueError("candidate must reproduce the local fallback regions")
    if (
        methods["baseline"].status == "supported"
        and not methods["full_veto"].context_evaluated
    ):
        raise ValueError("full veto requires context for a baseline proposal")
    if candidate.context_evaluated != (local.status == "supported"):
        raise ValueError("candidate context must run only on a local proposal")
    for before, after in (
        (methods["baseline"], methods["full_veto"]),
        (local, candidate),
    ):
        if after.candidate_id is not None and after.candidate_id != before.candidate_id:
            raise ValueError("context veto cannot promote or change a local selection")


def _stages(decisions: list[BudgetedDecision]) -> dict[str, object]:
    attempts = sum(item.fallback_attempts for item in decisions)
    accepted = sum(item.mask_recovered for item in decisions)
    return {
        "fallback_attempts": attempts,
        "fallback_masks_accepted": accepted,
        "fallback_acceptance_rate": _rate(accepted, attempts),
        "fallback_queries": sum(item.fallback_attempts > 0 for item in decisions),
        "context_evaluations": sum(item.context_evaluated for item in decisions),
    }


def _summary(rows: list[_StudyRow[BudgetedDecision]]) -> dict[str, object]:
    methods = {}
    for method in METHODS:
        cohort = [row for row in rows if method in row.decisions]
        if cohort:
            methods[method] = {
                **_method_summary(cohort, method),
                **_stages([row.decisions[method] for row in cohort]),
            }
    return {
        "queries": len(rows),
        "physical_identity_truth_available": any(row.physical_truth for row in rows),
        "methods": methods,
        "full_veto_comparison": _veto_summary(rows, "baseline", "full_veto"),
        "candidate_veto_comparison": _veto_summary(
            rows, "candidate_local", "candidate"
        ),
    }


def evaluate_budgeted_study(
    queries: list[ForegroundQuery],
    decisions: list[BudgetedDecision],
    labels: list[ROILabel] | None = None,
) -> dict[str, object]:
    """Score paired query metadata with independent truth and bounded stage checks."""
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
        study="budgeted",
        model=BudgetedDecision,
        evaluate=evaluate_budgeted_study,
    )


if __name__ == "__main__":
    sys.exit(main())
