"""Offline cross-view contrastive ablations on a frozen detector cohort."""

import sys
from collections import Counter
from typing import Literal, Self

from pydantic import model_validator

from . import V1, Id, NonNegative
from .foreground_roi import ForegroundQuery
from .identity import EVIDENCE_STATUSES, EvidenceStatus, _elapsed_summary, _rate
from .mask_study import (
    _group_report,
    _index_study_rows,
    _outcomes,
    _study_cli,
    _StudyRow,
    bounded_cohort,
)
from .paired_roi import ROIDecision, ROILabel, _outcome

Method = Literal["baseline", "local", "contrastive", "oracle"]
PRIMARY: tuple[Method, ...] = ("baseline", "local", "contrastive")
METHODS: tuple[Method, ...] = (*PRIMARY, "oracle")


class ContrastiveDecision(V1):
    query_id: Id
    method: Method
    candidate_id: Id | None
    status: EvidenceStatus
    elapsed_ms: NonNegative

    def as_baseline(self) -> ROIDecision:
        return ROIDecision(
            version=self.version,
            query_id=self.query_id,
            method="detector",
            candidate_id=self.candidate_id,
            status=self.status,
            elapsed_ms=self.elapsed_ms,
        )

    @model_validator(mode="after")
    def check_selection(self) -> Self:
        self.as_baseline()
        return self

    def validate_query(self, query: ForegroundQuery) -> None:
        self.as_baseline().validate_query(query)
        if self.method == "oracle" and query.data_kind != "synthetic":
            raise ValueError("this oracle is only valid for generated controls")
        if self.status == "supported" and not bounded_cohort(query):
            raise ValueError("selection outside the bounded detector cohort")


def _validate_veto(methods: dict[str, ContrastiveDecision]) -> None:
    selected = methods["contrastive"].candidate_id
    if selected is not None and selected != methods["local"].candidate_id:
        raise ValueError("context veto cannot promote or change a local selection")


def _method_summary(
    rows: list[_StudyRow[ContrastiveDecision]], method: Method
) -> dict[str, object]:
    decisions = [row.decisions[method] for row in rows]
    counts = Counter(item.status for item in decisions)
    return {
        "queries": len(rows),
        "status_counts": {status: counts[status] for status in EVIDENCE_STATUSES},
        "selections": counts["supported"],
        "abstentions": len(rows) - counts["supported"],
        "elapsed_ms": _elapsed_summary([item.elapsed_ms for item in decisions]),
        "paired_delta_elapsed_ms_to_baseline": _elapsed_summary(
            [
                row.decisions[method].elapsed_ms - row.decisions["baseline"].elapsed_ms
                for row in rows
            ]
        ),
        "synthetic": _outcomes(
            [row for row in rows if row.query.data_kind == "synthetic"], method
        ),
        "physical": _outcomes([row for row in rows if row.physical_truth], method),
    }


def _veto_outcomes(
    rows: list[_StudyRow[ContrastiveDecision]],
) -> dict[str, object] | None:
    if not rows:
        return None
    outcomes = Counter(
        _outcome(row.decisions["local"].as_baseline(), row.label)
        for row in rows
        if row.label is not None
        and row.decisions["local"].candidate_id is not None
        and row.decisions["contrastive"].candidate_id is None
    )
    return {
        "labelled_queries": len(rows),
        "correct_selections_vetoed": outcomes["correct"],
        "false_selections_vetoed": outcomes["wrong"] + outcomes["unjustified"],
    }


def _veto_summary(rows: list[_StudyRow[ContrastiveDecision]]) -> dict[str, object]:
    local = [row.decisions["local"] for row in rows]
    contrastive = [row.decisions["contrastive"] for row in rows]
    pairs = list(zip(local, contrastive, strict=True))
    vetoed = sum(
        first.candidate_id is not None and second.candidate_id is None
        for first, second in pairs
    )
    supported = sum(item.candidate_id is not None for item in local)
    return {
        "local_selections": supported,
        "retained_selections": supported - vetoed,
        "vetoed_selections": vetoed,
        "veto_rate_local_selections": _rate(vetoed, supported),
        "changed_status": sum(first.status != second.status for first, second in pairs),
        "paired_delta_elapsed_ms_to_local": _elapsed_summary(
            [second.elapsed_ms - first.elapsed_ms for first, second in pairs]
        ),
        "synthetic": _veto_outcomes(
            [row for row in rows if row.query.data_kind == "synthetic"]
        ),
        "physical": _veto_outcomes([row for row in rows if row.physical_truth]),
    }


def _summary(rows: list[_StudyRow[ContrastiveDecision]]) -> dict[str, object]:
    methods = {}
    for method in METHODS:
        cohort = [row for row in rows if method in row.decisions]
        if cohort:
            methods[method] = _method_summary(cohort, method)
    return {
        "queries": len(rows),
        "physical_identity_truth_available": any(row.physical_truth for row in rows),
        "methods": methods,
        "context_veto_comparison": _veto_summary(rows),
    }


def evaluate_contrastive_study(
    queries: list[ForegroundQuery],
    decisions: list[ContrastiveDecision],
    labels: list[ROILabel] | None = None,
) -> dict[str, object]:
    """Compare local evidence with a context-only veto using paired metadata."""
    rows = _index_study_rows(
        queries,
        decisions,
        labels,
        methods_in_study=METHODS,
        primary=PRIMARY,
        validate_stages=_validate_veto,
    )
    return _group_report(rows, METHODS, _summary)


def main(argv: list[str] | None = None) -> int:
    return _study_cli(
        argv,
        description=__doc__,
        study="contrastive",
        model=ContrastiveDecision,
        evaluate=evaluate_contrastive_study,
    )


if __name__ == "__main__":
    sys.exit(main())
