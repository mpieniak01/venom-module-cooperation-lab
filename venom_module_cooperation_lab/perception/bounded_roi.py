"""Offline evaluation of detector, bounded automatic and oracle manual regions."""

import argparse
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, Protocol, Self, cast

from pydantic import Field, model_validator

from . import V1, Id, NonNegative
from .identity import EVIDENCE_STATUSES, EvidenceStatus, _elapsed_summary, _load, _rate
from .paired_roi import (
    Method,
    ROIDecision,
    ROILabel,
    ROIQuery,
    _diagnostics,
    _outcome,
    _Row,
    _rows,
    _scored,
)

StudyMethod = Literal["detector", "automatic", "manual"]
METHODS: tuple[StudyMethod, ...] = ("detector", "automatic", "manual")
MAX_ATTEMPTS = 100
MAX_ATTEMPTS_PER_CANDIDATE = 25
Bounds = Annotated[int, Field(ge=0)]
BOUND_FIELDS = {"planned_hypotheses", "attempted_hypotheses", "search_complete"}


def _oracle_available(query: ROIQuery) -> bool:
    return (
        query.data_kind == "physical"
        and query.annotation_provenance == "independent_manual"
    ) or (query.data_kind == "synthetic" and query.annotation_provenance == "synthetic")


class BoundedROIDecision(V1):
    query_id: Id
    method: StudyMethod
    candidate_id: Id | None
    status: EvidenceStatus
    elapsed_ms: NonNegative | None
    planned_hypotheses: Bounds | None = None
    attempted_hypotheses: Bounds | None = None
    search_complete: bool | None = None

    def as_baseline(self) -> ROIDecision:
        # The automatic search only examines the detector-based candidate cohort.
        method: Method = "manual" if self.method == "manual" else "detector"
        return ROIDecision(
            version=self.version,
            query_id=self.query_id,
            method=method,
            candidate_id=self.candidate_id,
            status=self.status,
            elapsed_ms=self.elapsed_ms,
        )

    @model_validator(mode="after")
    def validate_decision(self) -> Self:
        self.as_baseline()
        if self.method != "automatic":
            if BOUND_FIELDS & self.model_fields_set:
                raise ValueError("search accounting is only valid for automatic")
            return self
        self._validate_search()
        return self

    def _validate_search(self) -> None:
        planned = self.planned_hypotheses
        attempted = self.attempted_hypotheses
        if planned is None or attempted is None or self.search_complete is None:
            raise ValueError("automatic decision requires search accounting")
        if attempted > min(planned, MAX_ATTEMPTS):
            raise ValueError("search exceeded its planned or hard limit")
        if self.search_complete and (attempted == 0 or attempted != planned):
            raise ValueError("completed search omitted planned hypotheses")
        complete_status = self.status in {
            "supported",
            "ambiguous",
            "insufficient_evidence",
        }
        if self.search_complete != complete_status:
            raise ValueError("search completeness differs from evidence status")
        if self.status in {"reference_unavailable", "candidate_missing"} and (
            planned or attempted
        ):
            raise ValueError("no search without reference and candidates")


@dataclass(frozen=True)
class _StudyRow:
    baseline: _Row
    automatic: _Row
    search: BoundedROIDecision

    @property
    def query(self) -> ROIQuery:
        return self.baseline.query

    @property
    def label(self) -> ROILabel | None:
        return self.baseline.label

    @property
    def physical_truth(self) -> bool:
        return self.baseline.physical_truth

    @property
    def synthetic_truth(self) -> bool:
        return self.label is not None and self.label.provenance == "synthetic"


def _study_rows(
    queries: list[ROIQuery],
    decisions: list[BoundedROIDecision],
    labels: list[ROILabel] | None,
) -> list[_StudyRow]:
    baseline = _rows(
        queries,
        [item.as_baseline() for item in decisions if item.method != "automatic"],
        labels,
    )
    automatic = {
        item.query_id: item for item in decisions if item.method == "automatic"
    }
    if len(automatic) != sum(item.method == "automatic" for item in decisions):
        raise ValueError("duplicate automatic decision")
    if automatic.keys() != {query.query_id for query in queries}:
        raise ValueError("automatic coverage differs from manifest")
    return [_study_row(row, automatic[row.query.query_id]) for row in baseline]


def _study_row(row: _Row, search: BoundedROIDecision) -> _StudyRow:
    query = row.query
    if (
        row.label
        and row.label.provenance == "synthetic"
        and query.data_kind != "synthetic"
    ):
        raise ValueError("physical query cannot carry synthetic truth")
    if query.annotation_provenance == "synthetic" and query.data_kind != "synthetic":
        raise ValueError("physical query cannot carry synthetic annotations")
    selection = search.as_baseline()
    selection.validate_query(query)
    available = query.available_candidates("detector")
    if (search.attempted_hypotheses or 0) > MAX_ATTEMPTS_PER_CANDIDATE * len(available):
        raise ValueError("attempts exceed the available detector regions")
    if search.search_complete and (
        len(query.candidates) > MAX_ATTEMPTS // MAX_ATTEMPTS_PER_CANDIDATE
        or len(available) != len(query.candidates)
        or (search.attempted_hypotheses or 0) < len(available)
    ):
        raise ValueError("completed search lacks coverage of the available cohort")
    if not _oracle_available(query):
        if row.decisions["manual"].status != "reference_unavailable":
            raise ValueError("manual decision requires independent oracle annotations")
        # An automatic proposal must not contribute a manual reference opportunity.
        query = query.model_copy(update={"reference_manual_roi": None})
    baseline = _Row(query, row.decisions, row.label)
    automatic = _Row(
        query,
        {"detector": selection, "manual": row.decisions["manual"]},
        row.label,
    )
    return _StudyRow(baseline, automatic, search)


def _costs(rows: list[_StudyRow]) -> dict[str, object]:
    durations = [
        row.search.elapsed_ms - row.baseline.decisions["detector"].elapsed_ms
        for row in rows
        if row.search.elapsed_ms is not None
        and row.baseline.decisions["detector"].elapsed_ms is not None
    ]
    planned = sum(row.search.planned_hypotheses or 0 for row in rows)
    attempted = sum(row.search.attempted_hypotheses or 0 for row in rows)
    completed = sum(row.search.search_complete is True for row in rows)
    status_counts = Counter(
        (row.search.search_complete, row.search.status) for row in rows
    )
    return {
        "planned_hypotheses": planned,
        "attempted_hypotheses": attempted,
        "coverage": _rate(attempted, planned),
        "complete_queries": completed,
        "incomplete_queries": len(rows) - completed,
        "status_by_completeness": {
            name: {
                status: status_counts[complete, status] for status in EVIDENCE_STATUSES
            }
            for complete, name in ((True, "complete"), (False, "incomplete"))
        },
        "hard_limit_per_query": MAX_ATTEMPTS,
        "paired_delta_elapsed_ms": _elapsed_summary(durations),
    }


def _method_mapping(report: dict[str, object]) -> dict[str, object]:
    return cast(dict[str, object], report["methods"])


def _study_diagnostics(rows: list[_StudyRow]) -> dict[str, object]:
    report = _diagnostics([row.baseline for row in rows])
    automatic = _diagnostics([row.automatic for row in rows])
    _method_mapping(report)["automatic"] = _method_mapping(automatic)["detector"]
    manual = cast(dict[str, object], _method_mapping(report)["manual"])
    manual["oracle_eligible_queries"] = sum(
        _oracle_available(row.query) for row in rows
    )
    manual["queries_with_candidate_regions"] = sum(
        bool(row.query.available_candidates("manual")) and _oracle_available(row.query)
        for row in rows
    )
    report["label_visibility"] = [
        {
            "provenance": provenance,
            "reference_visibility": reference,
            "target_visibility": target,
            "queries": count,
        }
        for (provenance, reference, target), count in sorted(
            Counter(
                (
                    row.label.provenance,
                    row.label.reference_visibility,
                    row.label.target_visibility,
                )
                if row.label is not None
                else ("unavailable", "unknown", "unknown")
                for row in rows
            ).items()
        )
    ]
    report["automatic_provenance"] = "bounded_detector_region_search"
    report["automatic_search"] = _costs(rows)
    return report


def _study_scores(rows: list[_StudyRow]) -> dict[str, object] | None:
    report = _scored([row.baseline for row in rows])
    automatic = _scored([row.automatic for row in rows])
    if report is None or automatic is None:
        return None
    _method_mapping(report)["automatic"] = _method_mapping(automatic)["detector"]
    auto_outcomes = [
        (
            _outcome(row.baseline.decisions["detector"], row.label),
            _outcome(row.automatic.decisions["detector"], row.label),
        )
        for row in rows
        if row.label is not None
    ]
    gained = sum(old != "correct" and new == "correct" for old, new in auto_outcomes)
    lost = sum(old == "correct" and new != "correct" for old, new in auto_outcomes)
    present = sum(
        row.label is not None and row.label.truth == "present" for row in rows
    )
    report["paired_to_detector"] = {
        "manual": report["paired_to_detector"],
        "automatic": {
            "gained": gained,
            "lost": lost,
            "net": gained - lost,
            "gain_rate_present": _rate(gained - lost, present),
        },
    }
    return report


def _summarize(rows: list[_StudyRow]) -> dict[str, object]:
    physical = [row for row in rows if row.physical_truth]
    synthetic = [row for row in rows if row.synthetic_truth]
    unlabelled = [
        row for row in rows if not row.physical_truth and not row.synthetic_truth
    ]
    return {
        "diagnostics": _study_diagnostics(rows),
        "physical_identity_truth_available": bool(physical),
        "physical": _study_scores(physical),
        "physical_diagnostics": _study_diagnostics(physical),
        "synthetic_controls": _study_scores(synthetic),
        "synthetic_diagnostics": _study_diagnostics(synthetic),
        "unlabelled_diagnostics": _study_diagnostics(unlabelled),
    }


class _QualificationRow(Protocol):
    @property
    def query(self) -> ROIQuery: ...

    @property
    def label(self) -> ROILabel | None: ...

    @property
    def physical_truth(self) -> bool: ...

    @property
    def baseline(self) -> _Row: ...

    @property
    def automatic(self) -> _Row: ...


def _qualification(
    dev: Sequence[_QualificationRow], test: Sequence[_QualificationRow]
) -> dict[str, object]:
    dev_physical = [row for row in dev if row.query.data_kind == "physical"]
    physical = [row for row in test if row.query.data_kind == "physical"]
    labeled = [row for row in physical if row.physical_truth]
    present = [row for row in labeled if row.label and row.label.truth == "present"]
    outcomes = [
        (
            _outcome(row.baseline.decisions["detector"], row.label),
            _outcome(row.automatic.decisions["detector"], row.label),
        )
        for row in labeled
        if row.label is not None
    ]
    found = sum(new == "correct" for _, new in outcomes)
    baseline = sum(old == "correct" for old, _ in outcomes)
    false = sum(new in {"wrong", "unjustified"} for _, new in outcomes)
    sessions = len({row.query.session_id for row in present})
    controls = len(labeled) - len(present)
    truths = {row.label.truth for row in labeled if row.label is not None}
    checks = {
        "physical_dev_scope_complete": bool(dev_physical)
        and all(row.physical_truth for row in dev_physical),
        "independent_labels_complete": bool(physical) and len(physical) == len(labeled),
        "at_least_36_present_queries": len(present) >= 36,
        "at_least_three_present_sessions": sessions >= 3,
        "negative_and_ambiguous_controls": {"absent", "ambiguous"} <= truths,
        "at_least_18_negative_and_ambiguous_controls": controls >= 18,
        "recovery_at_least_70_percent": bool(present)
        and 10 * found >= 7 * len(present),
        "paired_gain_at_least_15_pp": bool(present)
        and 20 * (found - baseline) >= 3 * len(present),
        "zero_false_selections": bool(labeled) and false == 0,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "physical_test_queries": len(physical),
        "independently_labeled_queries": len(labeled),
        "present_queries": len(present),
        "present_sessions": sessions,
        "negative_and_ambiguous_controls": controls,
        "automatic_recovery_rate_present": _rate(found, len(present)),
        "net_gain_rate_present": _rate(found - baseline, len(present)),
        "automatic_false_selections": false if labeled else None,
    }


def evaluate_bounded_roi(
    queries: list[ROIQuery],
    decisions: list[BoundedROIDecision],
    labels: list[ROILabel] | None = None,
) -> dict[str, object]:
    """Evaluate the same fixed query and candidate IDs with three methods."""
    rows = _study_rows(queries, decisions, labels)
    splits: dict[str, list[_StudyRow]] = {"dev": [], "test": []}
    for row in rows:
        splits[row.query.split].append(row)
    summaries = {}
    for split, group in splits.items():
        if not group:
            continue
        sessions: dict[str, list[_StudyRow]] = defaultdict(list)
        directions: dict[tuple[str, str], list[_StudyRow]] = defaultdict(list)
        for row in group:
            sessions[row.query.session_id].append(row)
            directions[(row.query.reference_source, row.query.candidate_source)].append(
                row
            )
        summaries[split] = {
            **_summarize(group),
            "sessions": {
                session: _summarize(items) for session, items in sessions.items()
            },
            "directions": [
                {
                    "reference_source": reference,
                    "candidate_source": candidate,
                    **_summarize(items),
                }
                for (reference, candidate), items in sorted(directions.items())
            ],
        }
    return {
        "version": 1,
        "methods": METHODS,
        "physical_identity_truth_available": any(row.physical_truth for row in rows),
        "splits": summaries,
        "qualification": _qualification(splits["dev"], splits["test"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, help="Additional trusted evidence directory"
    )
    parser.add_argument("--queries", required=True, type=Path)
    parser.add_argument("--decisions", required=True, type=Path)
    parser.add_argument("--labels", type=Path)
    args = parser.parse_args(argv)
    try:
        queries = _load(args.queries, ROIQuery, args.root)
        decisions = _load(args.decisions, BoundedROIDecision, args.root)
        labels = _load(args.labels, ROILabel, args.root) if args.labels else None
        report = evaluate_bounded_roi(queries, decisions, labels)
    except (OSError, ValueError):
        print("Invalid bounded ROI evaluation inputs.", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
