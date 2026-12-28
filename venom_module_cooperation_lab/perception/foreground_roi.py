"""Paired offline evaluation of foreground proposals and background controls."""

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, Self, cast

from pydantic import Field, model_validator

from . import V1, Id, NonNegative, Record
from .bounded_roi import (
    BoundedROIDecision,
    _method_mapping,
    _qualification,
    _study_diagnostics,
    _study_rows,
    _study_scores,
    _StudyRow,
)
from .identity import EvidenceStatus, _elapsed_summary, _load, _rate
from .paired_roi import (
    ROIDecision,
    ROILabel,
    ROIQuery,
    _diagnostics,
    _outcome,
    _Row,
    _scored,
)

METHODS = ("detector", "automatic", "manual", "foreground")
MaskMode = Literal["provided_mask", "bbox_proxy", "unavailable"]
MaskSource = Literal[
    "semantic_segformer",
    "estimated_grabcut",
    "generator_oracle",
    "independent_manual",
    "bbox_proxy",
    "unavailable",
]
ORACLE_SOURCES = {"generator_oracle", "independent_manual"}
ProposalStatus = Literal["proposal_supported", "ambiguous", "abstain", "unavailable"]
Bounds = Annotated[int, Field(ge=0)]
MAX_CANDIDATES = 4
MAX_CHANNEL_ATTEMPTS = 25
MAX_ATTEMPTS = 2 * MAX_CANDIDATES * MAX_CHANNEL_ATTEMPTS


def _validate_mask_source(mode: MaskMode, source: MaskSource) -> None:
    if mode == "provided_mask":
        if source in {"bbox_proxy", "unavailable"}:
            raise ValueError("provided mask has no source")
    elif mode != source:
        raise ValueError("mask mode and source differ")


class ForegroundQuery(ROIQuery):
    control_stratum: Id = "standard"


class ChannelDiagnostic(Record):
    status: ProposalStatus
    planned_hypotheses: Annotated[int, Field(ge=0, le=MAX_CHANNEL_ATTEMPTS)]
    attempted_hypotheses: Bounds

    @model_validator(mode="after")
    def check_attempts(self) -> Self:
        if self.attempted_hypotheses > self.planned_hypotheses:
            raise ValueError("channel exceeded planned hypotheses")
        if self.status == "proposal_supported" and self.attempted_hypotheses == 0:
            raise ValueError("channel support requires attempted hypotheses")
        return self


class ForegroundCandidate(Record):
    candidate_id: Id
    status: ProposalStatus
    reason: Id
    mask_mode: MaskMode
    mask_source: MaskSource
    foreground: ChannelDiagnostic
    background: ChannelDiagnostic

    @model_validator(mode="after")
    def check_support(self) -> Self:
        _validate_mask_source(self.mask_mode, self.mask_source)
        if self.status == "proposal_supported" and (
            self.mask_mode != "provided_mask"
            or self.foreground.status != "proposal_supported"
        ):
            raise ValueError("candidate support requires provided foreground evidence")
        return self

    @property
    def planned(self) -> int:
        return self.foreground.planned_hypotheses + self.background.planned_hypotheses

    @property
    def attempted(self) -> int:
        return (
            self.foreground.attempted_hypotheses + self.background.attempted_hypotheses
        )


class ForegroundDecision(V1):
    query_id: Id
    method: Literal["foreground"]
    candidate_id: Id | None
    status: EvidenceStatus
    elapsed_ms: NonNegative | None
    reason: Id
    planned_hypotheses: Bounds
    attempted_hypotheses: Bounds
    search_complete: bool
    reference_mask_mode: MaskMode
    reference_mask_source: MaskSource
    candidates: tuple[ForegroundCandidate, ...]
    margin: NonNegative | None = None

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
    def check_evidence(self) -> Self:
        self.as_baseline()
        _validate_mask_source(self.reference_mask_mode, self.reference_mask_source)
        if self.attempted_hypotheses > min(self.planned_hypotheses, MAX_ATTEMPTS):
            raise ValueError("foreground search exceeded its planned or hard limit")
        if sum(item.attempted for item in self.candidates) != self.attempted_hypotheses:
            raise ValueError("attempt count differs from candidate diagnostics")
        if sum(item.planned for item in self.candidates) > self.planned_hypotheses:
            raise ValueError("planned count below candidate diagnostics")
        if len({item.candidate_id for item in self.candidates}) != len(self.candidates):
            raise ValueError("duplicate candidate diagnostic")
        if self.status in {"reference_unavailable", "candidate_missing"} and (
            self.attempted_hypotheses or self.planned_hypotheses
        ):
            raise ValueError("search requires a reference and candidates")
        self._check_completeness()
        self._check_selection()
        return self

    def _check_completeness(self) -> None:
        if self.search_complete and (
            not self.candidates
            or self.attempted_hypotheses == 0
            or self.attempted_hypotheses != self.planned_hypotheses
            or any(
                item.status == "unavailable"
                or item.foreground.attempted_hypotheses == 0
                for item in self.candidates
            )
        ):
            raise ValueError("complete foreground search omitted candidate work")
        if self.search_complete != (
            self.status in {"supported", "ambiguous", "insufficient_evidence"}
        ):
            raise ValueError("foreground completeness differs from evidence status")

    def _check_selection(self) -> None:
        if self.status != "supported":
            return
        if self.reference_mask_mode != "provided_mask":
            raise ValueError("reference mask is not provided")
        supported = [
            item.candidate_id
            for item in self.candidates
            if item.status == "proposal_supported"
        ]
        if supported != [self.candidate_id] or any(
            item.mask_mode != "provided_mask"
            or item.status in {"ambiguous", "unavailable"}
            or item.foreground.status in {"ambiguous", "unavailable"}
            for item in self.candidates
        ):
            raise ValueError("selected foreground must be unique and fully evaluated")

    def validate_query(self, query: ForegroundQuery, *, oracle: bool) -> None:
        self.as_baseline().validate_query(query)
        available = query.available_candidates("detector")
        diagnostic_ids = {item.candidate_id for item in self.candidates}
        manifest_ids = {item.candidate_id for item in query.candidates}
        if diagnostic_ids - manifest_ids or any(
            item.candidate_id not in available
            and (item.attempted or item.status != "unavailable")
            for item in self.candidates
        ):
            raise ValueError("foreground diagnostic outside available detector regions")
        if self.search_complete and (
            len(available) != len(query.candidates)
            or len(available) > MAX_CANDIDATES
            or diagnostic_ids != available
        ):
            raise ValueError("complete foreground search lacks full cohort coverage")
        mask_sources = {self.reference_mask_source} | {
            item.mask_source for item in self.candidates
        }
        if oracle:
            self._validate_oracle(query, mask_sources)
        elif mask_sources & ORACLE_SOURCES:
            raise ValueError("primary foreground evidence cannot use oracle masks")

    def _validate_oracle(
        self, query: ForegroundQuery, sources: set[MaskSource]
    ) -> None:
        annotation = (
            "synthetic" if query.data_kind == "synthetic" else "independent_manual"
        )
        if query.annotation_provenance != annotation and (
            self.reference_mask_mode != "unavailable" or self.candidates
        ):
            raise ValueError("oracle requires independently sourced annotations")
        expected: MaskSource = (
            "generator_oracle"
            if query.data_kind == "synthetic"
            else "independent_manual"
        )
        if sources - {expected, "unavailable"}:
            raise ValueError("oracle mask source differs from annotation provenance")


@dataclass(frozen=True)
class _ForegroundRow:
    study: _StudyRow
    search: ForegroundDecision
    oracle: ForegroundDecision | None

    @property
    def query(self) -> ForegroundQuery:
        return cast(ForegroundQuery, self.study.query)

    def observation(self, decision: ForegroundDecision) -> _Row:
        return _Row(
            self.query,
            {
                "detector": decision.as_baseline(),
                "manual": self.study.baseline.decisions["manual"],
            },
            self.study.label,
        )


def _decision_index(
    queries: list[ForegroundQuery],
    decisions: list[ForegroundDecision],
    *,
    oracle: bool,
) -> dict[str, ForegroundDecision]:
    indexed = {item.query_id: item for item in decisions}
    if len(indexed) != len(decisions) or indexed.keys() != {
        item.query_id for item in queries
    }:
        raise ValueError("foreground decision coverage differs from manifest")
    for item in queries:
        indexed[item.query_id].validate_query(item, oracle=oracle)
    return indexed


def _foreground_rows(
    queries: list[ForegroundQuery],
    decisions: list[BoundedROIDecision],
    foreground: list[ForegroundDecision],
    labels: list[ROILabel] | None,
    oracle: list[ForegroundDecision] | None,
) -> list[_ForegroundRow]:
    baseline = _study_rows(list(queries), decisions, labels)
    automatic = _decision_index(queries, foreground, oracle=False)
    oracle_index = (
        _decision_index(queries, oracle, oracle=True) if oracle is not None else {}
    )
    return [
        _ForegroundRow(
            row, automatic[row.query.query_id], oracle_index.get(row.query.query_id)
        )
        for row in baseline
    ]


def _search_costs(
    decisions: list[ForegroundDecision], automatic: list[BoundedROIDecision]
) -> dict[str, object]:
    candidates = [candidate for item in decisions for candidate in item.candidates]
    planned = sum(item.planned_hypotheses for item in decisions)
    attempted = sum(item.attempted_hypotheses for item in decisions)
    return {
        "planned_hypotheses": planned,
        "attempted_hypotheses": attempted,
        "coverage": _rate(attempted, planned),
        "hard_limit_per_query": MAX_ATTEMPTS,
        "complete_queries": sum(item.search_complete for item in decisions),
        "incomplete_queries": sum(not item.search_complete for item in decisions),
        "reference_mask_modes": dict(
            Counter(item.reference_mask_mode for item in decisions)
        ),
        "candidate_mask_modes": dict(Counter(item.mask_mode for item in candidates)),
        "reference_mask_sources": dict(
            Counter(item.reference_mask_source for item in decisions)
        ),
        "candidate_mask_sources": dict(
            Counter(item.mask_source for item in candidates)
        ),
        "foreground_statuses": dict(
            Counter(item.foreground.status for item in candidates)
        ),
        "background_statuses": dict(
            Counter(item.background.status for item in candidates)
        ),
        "foreground_attempted": sum(
            item.foreground.attempted_hypotheses for item in candidates
        ),
        "background_attempted": sum(
            item.background.attempted_hypotheses for item in candidates
        ),
        "reason_counts": dict(Counter(item.reason for item in decisions)),
        "candidate_reason_counts": dict(Counter(item.reason for item in candidates)),
        "margin": _elapsed_summary(
            [item.margin for item in decisions if item.margin is not None]
        ),
        "paired_delta_elapsed_ms_to_automatic": _elapsed_summary(
            [
                new.elapsed_ms - old.elapsed_ms
                for new, old in zip(decisions, automatic, strict=True)
                if new.elapsed_ms is not None and old.elapsed_ms is not None
            ]
        ),
    }


def _method_rows(
    rows: list[_ForegroundRow], *, oracle: bool
) -> tuple[list[ForegroundDecision], list[_Row]]:
    decisions = []
    observed = []
    for row in rows:
        decision = row.oracle if oracle else row.search
        if decision is not None:
            decisions.append(decision)
            observed.append(row.observation(decision))
    return decisions, observed


def _diagnostic_summary(
    rows: list[_ForegroundRow], include_oracle: bool
) -> dict[str, object]:
    report = _study_diagnostics([row.study for row in rows])
    automatic = [row.study.search for row in rows]
    methods = ("foreground", "foreground_oracle") if include_oracle else ("foreground",)
    for method in methods:
        decisions, observed = _method_rows(rows, oracle=method == "foreground_oracle")
        _method_mapping(report)[method] = _method_mapping(_diagnostics(observed))[
            "detector"
        ]
        report[f"{method}_search"] = _search_costs(decisions, automatic)
    return report


def _paired_gain(old: list[_Row], new: list[_Row]) -> dict[str, object]:
    pairs = [
        (
            _outcome(a.decisions["detector"], b.label),
            _outcome(b.decisions["detector"], b.label),
        )
        for a, b in zip(old, new, strict=True)
        if b.label is not None
    ]
    gained = sum(first != "correct" and second == "correct" for first, second in pairs)
    lost = sum(first == "correct" and second != "correct" for first, second in pairs)
    present = sum(row.label is not None and row.label.truth == "present" for row in new)
    false_removed = sum(
        first in {"wrong", "unjustified"} and second not in {"wrong", "unjustified"}
        for first, second in pairs
    )
    false_added = sum(
        first not in {"wrong", "unjustified"} and second in {"wrong", "unjustified"}
        for first, second in pairs
    )
    return {
        "gained": gained,
        "lost": lost,
        "net": gained - lost,
        "gain_rate_present": _rate(gained - lost, present),
        "false_selections_removed": false_removed,
        "false_selections_added": false_added,
    }


def _score_summary(
    rows: list[_ForegroundRow], include_oracle: bool
) -> dict[str, object] | None:
    report = _study_scores([row.study for row in rows])
    if report is None:
        return None
    paired_detector = cast(dict[str, object], report["paired_to_detector"])
    paired_automatic = {}
    methods = ("foreground", "foreground_oracle") if include_oracle else ("foreground",)
    for method in methods:
        _, observed = _method_rows(rows, oracle=method == "foreground_oracle")
        scores = _scored(observed)
        assert scores is not None
        _method_mapping(report)[method] = _method_mapping(scores)["detector"]
        paired_detector[method] = _paired_gain(
            [row.study.baseline for row in rows], observed
        )
        paired_automatic[method] = _paired_gain(
            [row.study.automatic for row in rows], observed
        )
    report["paired_to_automatic"] = paired_automatic
    return report


def _summarize(rows: list[_ForegroundRow], include_oracle: bool) -> dict[str, object]:
    physical = [row for row in rows if row.study.physical_truth]
    synthetic = [row for row in rows if row.study.synthetic_truth]
    unlabelled = [
        row
        for row in rows
        if not row.study.physical_truth and not row.study.synthetic_truth
    ]
    return {
        "diagnostics": _diagnostic_summary(rows, include_oracle),
        "physical_identity_truth_available": bool(physical),
        "physical": _score_summary(physical, include_oracle),
        "physical_diagnostics": _diagnostic_summary(physical, include_oracle),
        "synthetic_controls": _score_summary(synthetic, include_oracle),
        "synthetic_diagnostics": _diagnostic_summary(synthetic, include_oracle),
        "unlabelled_diagnostics": _diagnostic_summary(unlabelled, include_oracle),
    }


def _qualify(
    dev: list[_ForegroundRow], test: list[_ForegroundRow]
) -> dict[str, object]:
    def qualification_rows(items: list[_ForegroundRow]) -> list[_StudyRow]:
        return [
            _StudyRow(row.study.baseline, row.observation(row.search), row.study.search)
            for row in items
        ]

    result = _qualification(qualification_rows(dev), qualification_rows(test))
    result["foreground_recovery_rate_present"] = result.pop(
        "automatic_recovery_rate_present"
    )
    result["foreground_false_selections"] = result.pop("automatic_false_selections")
    return result


def evaluate_foreground_roi(
    queries: list[ForegroundQuery],
    decisions: list[BoundedROIDecision],
    foreground: list[ForegroundDecision],
    labels: list[ROILabel] | None = None,
    oracle: list[ForegroundDecision] | None = None,
) -> dict[str, object]:
    """Evaluate same-cohort proposals, keeping oracle and physical truth separate."""
    rows = _foreground_rows(queries, decisions, foreground, labels, oracle)
    splits: dict[str, list[_ForegroundRow]] = {"dev": [], "test": []}
    for row in rows:
        splits[row.query.split].append(row)
    summaries = {}
    include_oracle = oracle is not None
    for split, group in splits.items():
        if not group:
            continue
        sessions: dict[str, list[_ForegroundRow]] = defaultdict(list)
        directions: dict[tuple[str, str], list[_ForegroundRow]] = defaultdict(list)
        strata: dict[str, list[_ForegroundRow]] = defaultdict(list)
        for row in group:
            sessions[row.query.session_id].append(row)
            directions[(row.query.reference_source, row.query.candidate_source)].append(
                row
            )
            strata[row.query.control_stratum].append(row)
        summaries[split] = {
            **_summarize(group, include_oracle),
            "sessions": {
                key: _summarize(items, include_oracle)
                for key, items in sessions.items()
            },
            "directions": [
                {
                    "reference_source": reference,
                    "candidate_source": candidate,
                    **_summarize(items, include_oracle),
                }
                for (reference, candidate), items in sorted(directions.items())
            ],
            "control_strata": {
                key: _summarize(items, include_oracle)
                for key, items in sorted(strata.items())
            },
        }
    methods = (*METHODS, "foreground_oracle") if include_oracle else METHODS
    return {
        "version": 1,
        "methods": methods,
        "physical_identity_truth_available": any(
            row.study.physical_truth for row in rows
        ),
        "splits": summaries,
        "qualification": _qualify(splits["dev"], splits["test"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, help="Additional trusted evidence directory"
    )
    parser.add_argument("--queries", required=True, type=Path)
    parser.add_argument("--decisions", required=True, type=Path)
    parser.add_argument("--foreground", required=True, type=Path)
    parser.add_argument("--oracle", type=Path)
    parser.add_argument("--labels", type=Path)
    args = parser.parse_args(argv)
    try:
        queries = _load(args.queries, ForegroundQuery, args.root)
        decisions = _load(args.decisions, BoundedROIDecision, args.root)
        foreground = _load(args.foreground, ForegroundDecision, args.root)
        oracle = (
            _load(args.oracle, ForegroundDecision, args.root) if args.oracle else None
        )
        labels = _load(args.labels, ROILabel, args.root) if args.labels else None
        report = evaluate_foreground_roi(queries, decisions, foreground, labels, oracle)
    except (OSError, ValueError):
        print("Invalid foreground ROI evaluation inputs.", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
