"""Offline evaluation of the same identity queries with detector and manual ROIs."""

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from . import V1, Id, NonNegative, Record
from .identity import (
    EVIDENCE_STATUSES,
    TRUTHS,
    EvidenceStatus,
    Truth,
    _elapsed_summary,
    _load,
    _rate,
)

Method = Literal["detector", "manual"]
METHODS: tuple[Method, ...] = ("detector", "manual")
Coordinate = Annotated[float, Field(ge=0, le=1)]
ROI = tuple[Coordinate, Coordinate, Coordinate, Coordinate]
Visibility = Literal["visible", "not_visible", "unknown"]
Outcome = Literal["correct", "wrong", "unjustified", "abstain"]
OUTCOMES: tuple[Outcome, ...] = ("correct", "wrong", "unjustified", "abstain")
VISIBILITIES: tuple[Visibility, ...] = ("visible", "not_visible", "unknown")
Split = Literal["dev", "test"]


def _validate_roi(roi: ROI | None) -> None:
    if roi is not None and (roi[0] >= roi[2] or roi[1] >= roi[3]):
        raise ValueError("ROI has no positive area")


class CandidateROI(Record):
    candidate_id: Id
    detector_roi: ROI | None
    manual_roi: ROI | None

    @model_validator(mode="after")
    def positive_area(self) -> Self:
        _validate_roi(self.detector_roi)
        _validate_roi(self.manual_roi)
        if self.detector_roi is None and self.manual_roi is None:
            raise ValueError("candidate has no region in either method")
        return self

    def region(self, method: Method) -> ROI | None:
        return self.detector_roi if method == "detector" else self.manual_roi


class ROIQuery(V1):
    query_id: Id
    session_id: Id
    split: Split
    reference_origin_id: Id
    candidate_origin_id: Id
    reference_source: Id
    candidate_source: Id
    data_kind: Literal["physical", "synthetic"]
    reference_detector_roi: ROI | None
    reference_manual_roi: ROI | None
    candidates: tuple[CandidateROI, ...]
    annotation_provenance: Literal[
        "independent_manual", "synthetic", "automatic", "unavailable"
    ]
    annotation_id: Id | None
    calibration_state: Literal["independently_validated", "proposed", "unavailable"]
    calibration_id: Id | None

    @model_validator(mode="after")
    def validate_manifest_row(self) -> Self:
        _validate_roi(self.reference_detector_roi)
        _validate_roi(self.reference_manual_roi)
        if self.reference_source == self.candidate_source:
            raise ValueError("paired ROI study requires two distinct sources")
        if self.reference_origin_id == self.candidate_origin_id:
            raise ValueError("paired ROI study requires distinct capture origins")
        if len({c.candidate_id for c in self.candidates}) != len(self.candidates):
            raise ValueError("duplicate candidate ID")
        self._validate_annotation()
        if (self.calibration_id is None) != (self.calibration_state == "unavailable"):
            raise ValueError("calibration state requires matching provenance ID")
        return self

    def _validate_annotation(self) -> None:
        if (self.annotation_id is None) != (
            self.annotation_provenance == "unavailable"
        ):
            raise ValueError("annotation state requires matching provenance ID")
        if self.annotation_provenance == "unavailable" and (
            self.reference_manual_roi is not None
            or any(c.manual_roi is not None for c in self.candidates)
        ):
            raise ValueError("manual regions have no annotation provenance")
        if (
            self.data_kind == "synthetic"
            and self.annotation_provenance == "independent_manual"
        ):
            raise ValueError("synthetic regions cannot be physical annotations")

    def reference(self, method: Method) -> ROI | None:
        return (
            self.reference_detector_roi
            if method == "detector"
            else self.reference_manual_roi
        )

    def available_candidates(self, method: Method) -> set[str]:
        return {c.candidate_id for c in self.candidates if c.region(method) is not None}


class ROIDecision(V1):
    query_id: Id
    method: Method
    candidate_id: Id | None
    status: EvidenceStatus
    elapsed_ms: NonNegative | None

    @model_validator(mode="after")
    def selection_matches_support(self) -> Self:
        if (self.candidate_id is not None) != (self.status == "supported"):
            raise ValueError("evidence status differs from decision")
        return self

    def validate_query(self, query: ROIQuery) -> None:
        available = query.available_candidates(self.method)
        if self.candidate_id is not None and self.candidate_id not in available:
            raise ValueError("selection outside available method regions")
        if self.status == "reference_unavailable":
            return
        if query.reference(self.method) is None:
            raise ValueError("method has no reference region")
        if not query.candidates:
            if self.status != "candidate_missing":
                raise ValueError("empty candidate set requires missing status")
        elif self.status == "candidate_missing":
            raise ValueError("candidate missing with nonempty candidate manifest")
        elif not available and self.status != "candidate_unavailable":
            raise ValueError("method has no available candidate regions")


class ROILabel(V1):
    query_id: Id
    provenance: Literal["independent_physical", "synthetic", "automatic"]
    label_id: Id
    reference_instance_id: Id
    truth: Truth
    target_candidate_id: Id | None
    reference_visibility: Visibility
    target_visibility: Visibility

    @model_validator(mode="after")
    def visibility_matches_truth(self) -> Self:
        if self.truth == "present":
            if (
                self.reference_visibility != "visible"
                or self.target_visibility != "visible"
            ):
                raise ValueError("present truth requires both views to be visible")
        elif self.target_candidate_id is not None:
            raise ValueError("nonpresent truth cannot identify a candidate")
        if self.truth == "absent" and (
            self.reference_visibility != "visible"
            or self.target_visibility != "not_visible"
        ):
            raise ValueError(
                "absent truth requires a visible reference and absent target"
            )
        return self

    def validate_query(self, query: ROIQuery) -> None:
        if self.provenance == "independent_physical" and query.data_kind != "physical":
            raise ValueError("synthetic query cannot carry independent physical truth")
        candidate_ids = {c.candidate_id for c in query.candidates}
        if (
            self.target_candidate_id is not None
            and self.target_candidate_id not in candidate_ids
        ):
            raise ValueError("label candidate outside query")


@dataclass(frozen=True)
class _Row:
    query: ROIQuery
    decisions: dict[Method, ROIDecision]
    label: ROILabel | None

    @property
    def physical_truth(self) -> bool:
        return (
            self.label is not None and self.label.provenance == "independent_physical"
        )


def _scope(rows: list[_Row]) -> dict[str, set[str]]:
    return {
        "session_id": {row.query.session_id for row in rows},
        "origin_id": {
            origin
            for row in rows
            for origin in (row.query.reference_origin_id, row.query.candidate_origin_id)
        },
        "reference_instance_id": {
            row.label.reference_instance_id for row in rows if row.label is not None
        },
    }


def _disjoint_splits(rows: list[_Row]) -> None:
    dev = _scope([row for row in rows if row.query.split == "dev"])
    test = _scope([row for row in rows if row.query.split == "test"])
    for attribute in dev:
        if dev[attribute] & test[attribute]:
            raise ValueError(f"{attribute} shared between splits")


def _rows(
    queries: list[ROIQuery], decisions: list[ROIDecision], labels: list[ROILabel] | None
) -> list[_Row]:
    index = {query.query_id: query for query in queries}
    if not queries or len(index) != len(queries):
        raise ValueError("empty manifest or duplicate query ID")
    found: dict[str, dict[Method, ROIDecision]] = {}
    for decision in decisions:
        query = index.get(decision.query_id)
        if query is None:
            raise ValueError("decision outside manifest")
        decision.validate_query(query)
        methods = found.setdefault(decision.query_id, {})
        if decision.method in methods:
            raise ValueError("duplicate method decision")
        methods[decision.method] = decision
    if any(set(found.get(query_id, {})) != set(METHODS) for query_id in index):
        raise ValueError("every query requires both method decisions")
    label_index = {label.query_id: label for label in labels or []}
    if labels is not None:
        if len(label_index) != len(labels) or set(label_index) != set(index):
            raise ValueError("label coverage differs from manifest")
        for label in labels:
            label.validate_query(index[label.query_id])
    rows = [
        _Row(query, found[query.query_id], label_index.get(query.query_id))
        for query in queries
    ]
    _disjoint_splits(rows)
    return rows


def _diagnostics(rows: list[_Row]) -> dict[str, object]:
    methods = {}
    for method in METHODS:
        decisions = [row.decisions[method] for row in rows]
        counts = Counter(decision.status for decision in decisions)
        timing = [
            decision.elapsed_ms
            for decision in decisions
            if decision.elapsed_ms is not None
        ]
        methods[method] = {
            "reference_regions": sum(
                row.query.reference(method) is not None for row in rows
            ),
            "queries_with_candidate_regions": sum(
                bool(row.query.available_candidates(method)) for row in rows
            ),
            "status_counts": {status: counts[status] for status in EVIDENCE_STATUSES},
            "selected": counts["supported"],
            "abstained": len(rows) - counts["supported"],
            "elapsed_ms": _elapsed_summary(timing),
        }
    directions = Counter(
        (row.query.reference_source, row.query.candidate_source) for row in rows
    )
    return {
        "queries": len(rows),
        "source_directions": [
            {
                "reference_source": reference,
                "candidate_source": candidate,
                "queries": count,
            }
            for (reference, candidate), count in sorted(directions.items())
        ],
        "data_kinds": dict(Counter(row.query.data_kind for row in rows)),
        "annotation_provenance": dict(
            Counter(row.query.annotation_provenance for row in rows)
        ),
        "calibration_states": dict(
            Counter(row.query.calibration_state for row in rows)
        ),
        "label_provenance": dict(
            Counter(
                row.label.provenance if row.label is not None else "unavailable"
                for row in rows
            )
        ),
        "methods": methods,
    }


def _outcome(decision: ROIDecision, label: ROILabel) -> Outcome:
    if decision.candidate_id is None:
        return "abstain"
    if label.truth == "ambiguous":
        return "unjustified"
    if label.truth == "present" and decision.candidate_id == label.target_candidate_id:
        return "correct"
    return "wrong"


def _score_method(
    rows: list[_Row], labels: list[ROILabel], method: Method, outcomes: list[Outcome]
) -> dict[str, object]:
    counts = Counter(outcomes)
    by_truth = Counter(
        (label.truth, outcome) for label, outcome in zip(labels, outcomes, strict=True)
    )
    opportunities = [
        label.truth == "present"
        and row.query.reference(method) is not None
        and label.target_candidate_id in row.query.available_candidates(method)
        for row, label in zip(rows, labels, strict=True)
    ]
    unnecessary = sum(
        opportunity and outcome == "abstain"
        for opportunity, outcome in zip(opportunities, outcomes, strict=True)
    )
    false_selections = counts["wrong"] + counts["unjustified"]
    return {
        "target_region_opportunities": sum(opportunities),
        "counts": {outcome: counts[outcome] for outcome in OUTCOMES},
        "counts_by_truth": {
            truth: {outcome: by_truth[truth, outcome] for outcome in OUTCOMES}
            for truth in TRUTHS
        },
        "necessary_abstain": counts["abstain"] - unnecessary,
        "unnecessary_abstain": unnecessary,
        "recovery_rate_present": _rate(
            counts["correct"], sum(label.truth == "present" for label in labels)
        ),
        "precision": _rate(counts["correct"], counts["correct"] + false_selections),
        "false_selections": false_selections,
    }


def _scored(rows: list[_Row]) -> dict[str, object] | None:
    if not rows:
        return None
    labels = [row.label for row in rows if row.label is not None]
    truths = Counter(label.truth for label in labels)
    outcomes = {
        method: [
            _outcome(row.decisions[method], label)
            for row, label in zip(rows, labels, strict=True)
        ]
        for method in METHODS
    }
    methods = {
        method: _score_method(rows, labels, method, outcomes[method])
        for method in METHODS
    }
    pairs = list(zip(outcomes["detector"], outcomes["manual"], strict=True))
    gained = sum(old != "correct" and new == "correct" for old, new in pairs)
    lost = sum(old == "correct" and new != "correct" for old, new in pairs)
    reference_visibility = Counter(label.reference_visibility for label in labels)
    target_visibility = Counter(label.target_visibility for label in labels)
    return {
        "queries": len(rows),
        "truth_counts": {truth: truths[truth] for truth in TRUTHS},
        "reference_visibility": {
            value: reference_visibility[value] for value in VISIBILITIES
        },
        "target_visibility": {
            value: target_visibility[value] for value in VISIBILITIES
        },
        "present_without_candidate": sum(
            label.truth == "present" and label.target_candidate_id is None
            for label in labels
        ),
        "methods": methods,
        "paired_to_detector": {
            "gained": gained,
            "lost": lost,
            "net": gained - lost,
            "gain_rate_present": _rate(gained - lost, truths["present"]),
        },
    }


def _summarize(rows: list[_Row]) -> dict[str, object]:
    physical = [row for row in rows if row.physical_truth]
    synthetic = [
        row
        for row in rows
        if row.label is not None and row.label.provenance == "synthetic"
    ]
    return {
        "diagnostics": _diagnostics(rows),
        "physical_identity_truth_available": bool(physical),
        "physical": _scored(physical),
        "synthetic_controls": _scored(synthetic),
    }


def _qualification(dev_rows: list[_Row], test_rows: list[_Row]) -> dict[str, object]:
    dev_physical = [row for row in dev_rows if row.query.data_kind == "physical"]
    physical = [row for row in test_rows if row.query.data_kind == "physical"]
    labeled = [row for row in physical if row.physical_truth]
    present = [row for row in labeled if row.label and row.label.truth == "present"]
    sessions = len({row.query.session_id for row in present})
    truths = {row.label.truth for row in labeled if row.label is not None}
    outcomes = {
        method: [
            _outcome(row.decisions[method], row.label)
            for row in labeled
            if row.label is not None
        ]
        for method in METHODS
    }
    manual_correct = outcomes["manual"].count("correct")
    detector_correct = outcomes["detector"].count("correct")
    false_selections = outcomes["manual"].count("wrong") + outcomes["manual"].count(
        "unjustified"
    )
    checks = {
        "physical_dev_scope_complete": bool(dev_physical)
        and all(row.physical_truth for row in dev_physical),
        "independent_labels_complete": bool(physical) and len(physical) == len(labeled),
        "manual_annotation_provenance": bool(physical)
        and all(
            row.query.annotation_provenance == "independent_manual" for row in physical
        ),
        "at_least_36_present_queries": len(present) >= 36,
        "at_least_three_present_sessions": sessions >= 3,
        "negative_and_ambiguous_controls": {"absent", "ambiguous"} <= truths,
        "recovery_at_least_70_percent": bool(present)
        and 10 * manual_correct >= 7 * len(present),
        "paired_gain_at_least_15_pp": bool(present)
        and 20 * (manual_correct - detector_correct) >= 3 * len(present),
        "zero_false_selections": bool(labeled) and false_selections == 0,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "physical_test_queries": len(physical),
        "independently_labeled_queries": len(labeled),
        "present_queries": len(present),
        "present_sessions": sessions,
        "manual_recovery_rate_present": _rate(manual_correct, len(present)),
        "net_gain_rate_present": _rate(manual_correct - detector_correct, len(present)),
        "manual_false_selections": false_selections if labeled else None,
    }


def evaluate_paired_roi(
    queries: list[ROIQuery],
    decisions: list[ROIDecision],
    labels: list[ROILabel] | None = None,
) -> dict[str, object]:
    """Evaluate frozen candidate IDs without promoting diagnostics to physical truth."""
    rows = _rows(queries, decisions, labels)
    splits: dict[Split, list[_Row]] = {"dev": [], "test": []}
    for row in rows:
        splits[row.query.split].append(row)
    summaries = {}
    for split, group in splits.items():
        if not group:
            continue
        sessions: dict[str, list[_Row]] = {}
        for row in group:
            sessions.setdefault(row.query.session_id, []).append(row)
        summaries[split] = {
            **_summarize(group),
            "sessions": {
                session: _summarize(items) for session, items in sessions.items()
            },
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
        decisions = _load(args.decisions, ROIDecision, args.root)
        labels = _load(args.labels, ROILabel, args.root) if args.labels else None
        summary = evaluate_paired_roi(queries, decisions, labels)
    except (OSError, ValueError):
        print("Invalid paired ROI evaluation inputs.", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
