"""Paired offline mask-quality and selective-refinement study (metadata only)."""

import argparse
import json
import sys
from abc import ABC, abstractmethod
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from math import isclose
from pathlib import Path
from statistics import mean
from typing import Annotated, Literal, Protocol, Self

from pydantic import Field, model_validator

from ..language.research_cli import write_new_report
from . import V1, Id, NonNegative, Record
from .bounded_roi import _qualification as _paired_qualification
from .foreground_roi import MAX_CANDIDATES, ForegroundQuery
from .identity import EvidenceStatus, _elapsed_summary, _load, _rate
from .paired_roi import ROIDecision, ROILabel, _disjoint_splits, _outcome, _Row

MaskMethod = Literal["baseline", "cheap", "refined", "selective", "oracle"]
MaskSource = Literal[
    "unavailable",
    "estimated_grabcut",
    "semantic_segformer",
    "instance_cheap",
    "instance_refined",
    "generator_oracle",
]
PRIMARY: tuple[MaskMethod, ...] = ("baseline", "cheap", "refined", "selective")
METHODS: tuple[MaskMethod, ...] = (*PRIMARY, "oracle")
Count = Annotated[int, Field(ge=0)]
Fraction = Annotated[float, Field(ge=0, le=1)]


class _Region(Record):
    candidate_id: Id | None
    mask_source: str
    iou: Fraction | None
    retained_true: Count | None
    retained_false: Count | None
    truth_supported: Count | None = None

    @model_validator(mode="after")
    def check_metrics(self) -> Self:
        measured = (self.iou, self.retained_true, self.retained_false)
        if self.mask_source == "unavailable" and (
            any(value is not None for value in measured)
            or self.truth_supported is not None
        ):
            raise ValueError("unavailable mask cannot carry quality measures")
        if any(value is not None for value in measured) != all(
            value is not None for value in measured
        ):
            raise ValueError("mask quality measures must be jointly present")
        if self.truth_supported is not None and (
            self.retained_true is None or self.retained_true > self.truth_supported
        ):
            raise ValueError("true retained support exceeds truth-mask support")
        if self.mask_source == "generator_oracle" and (
            self.iou != 1
            or self.retained_false != 0
            or (
                self.truth_supported is not None
                and self.retained_true != self.truth_supported
            )
        ):
            raise ValueError("generator mask is an exact diagnostic control")
        return self


class MaskRegion(_Region):
    mask_source: MaskSource


def bounded_cohort(query: ForegroundQuery) -> bool:
    return (
        query.reference_detector_roi is not None
        and 1
        <= len(query.available_candidates("detector"))
        == len(query.candidates)
        <= MAX_CANDIDATES
    )


class _Decision(V1, ABC):
    query_id: Id
    method: str
    candidate_id: Id | None
    status: EvidenceStatus
    elapsed_ms: NonNegative
    regions: tuple[_Region, ...]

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
        if self.status == "supported" and any(
            region.mask_source == "unavailable" for region in self.regions
        ):
            raise ValueError("selection needs masks for all competing detector regions")
        return self

    def _validate_cohort(self, query: ForegroundQuery) -> set[str]:
        self.as_baseline().validate_query(query)
        available = query.available_candidates("detector")
        expected = {None, *(item.candidate_id for item in query.candidates)}
        ids = {region.candidate_id for region in self.regions}
        if len(ids) != len(self.regions) or ids != expected:
            raise ValueError("mask coverage differs from the frozen detector cohort")
        return available

    def _validate_regions(
        self, query: ForegroundQuery, available: set[str], expected_source: str
    ) -> None:
        for region in self.regions:
            self._validate_region(query, region, available, expected_source)

    @staticmethod
    def _validate_region(
        query: ForegroundQuery,
        region: _Region,
        available: set[str],
        expected_source: str,
    ) -> None:
        if region.mask_source == "unavailable":
            return
        if (
            not query.reference_detector_roi
            if region.candidate_id is None
            else region.candidate_id not in available
        ):
            raise ValueError("mask outside available detector regions")
        if region.mask_source != expected_source:
            raise ValueError("mask source differs from the method and invoked stage")
        if query.data_kind == "synthetic" and region.iou is None:
            raise ValueError(
                "available generated region needs synthetic quality measures"
            )
        if query.data_kind == "physical" and region.iou is not None:
            raise ValueError("physical mask truth unavailable for this study")

    @abstractmethod
    def validate_query(self, query: ForegroundQuery) -> None: ...


class MaskDecision(_Decision):
    method: MaskMethod
    refined_invoked: bool
    regions: tuple[MaskRegion, ...]

    @model_validator(mode="after")
    def check_refinement(self) -> Self:
        if self.refined_invoked and self.method not in {"refined", "selective"}:
            raise ValueError("refinement can only run in the refinement methods")
        return self

    def validate_query(self, query: ForegroundQuery) -> None:
        available = self._validate_cohort(query)
        bounded = bounded_cohort(query)
        if (self.refined_invoked or self.status == "supported") and not bounded:
            raise ValueError("refinement or selection outside the detector work limit")
        if self.method == "refined" and self.refined_invoked != bounded:
            raise ValueError("comparison refinement must cover every eligible cohort")
        if self.method == "oracle" and query.data_kind != "synthetic":
            raise ValueError("this oracle is only valid for generated controls")
        self._validate_regions(query, available, self._expected_source(query))

    def _expected_source(self, query: ForegroundQuery) -> MaskSource:
        if self.method == "baseline":
            return (
                "estimated_grabcut"
                if query.data_kind == "synthetic"
                else "semantic_segformer"
            )
        if self.method == "oracle":
            return "generator_oracle"
        return "instance_refined" if self.refined_invoked else "instance_cheap"


class _PairedDecision(Protocol):
    @property
    def query_id(self) -> str: ...

    @property
    def method(self) -> str: ...

    def as_baseline(self) -> ROIDecision: ...

    def validate_query(self, query: ForegroundQuery) -> None: ...


@dataclass(frozen=True)
class _StudyRow[DecisionT: _PairedDecision]:
    query: ForegroundQuery
    decisions: dict[str, DecisionT]
    label: ROILabel | None

    @property
    def physical_truth(self) -> bool:
        return (
            self.label is not None and self.label.provenance == "independent_physical"
        )

    @property
    def baseline(self) -> _Row:
        return _Row(
            self.query,
            {"detector": self.decisions["baseline"].as_baseline()},
            self.label,
        )

    @property
    def automatic(self) -> _Row:
        return _Row(
            self.query,
            {"detector": self.decisions["selective"].as_baseline()},
            self.label,
        )


def _same_stage(actual: _Decision, expected: _Decision, elapsed: float) -> None:
    if (
        actual.status != expected.status
        or actual.candidate_id != expected.candidate_id
        or {item.candidate_id: item for item in actual.regions}
        != {item.candidate_id: item for item in expected.regions}
        or not isclose(actual.elapsed_ms, elapsed, rel_tol=1e-9, abs_tol=1e-6)
    ):
        raise ValueError(
            "selective decision does not reproduce the chosen stage and cost"
        )


def _validate_stages(methods: dict[str, MaskDecision]) -> None:
    cheap, refined, selective = (
        methods["cheap"],
        methods["refined"],
        methods["selective"],
    )
    if not refined.refined_invoked:
        _same_stage(refined, cheap, cheap.elapsed_ms)
    expected_call = refined.refined_invoked and cheap.status != "supported"
    if selective.refined_invoked != expected_call:
        raise ValueError("selective refinement disagrees with the frozen policy")
    expected = refined if expected_call else cheap
    elapsed = cheap.elapsed_ms + (refined.elapsed_ms if expected_call else 0)
    _same_stage(selective, expected, elapsed)
    _validate_truth_support(methods.values())


def _validate_truth_support(decisions: Iterable[_Decision]) -> None:
    # The independent truth-support denominator is a property of the same region.
    regions = [region for decision in decisions for region in decision.regions]
    denominators: dict[str | None, int] = {}
    for region in regions:
        count = region.truth_supported
        if (
            count is not None
            and denominators.setdefault(region.candidate_id, count) != count
        ):
            raise ValueError("truth-mask feature denominator differs between methods")
    for region in regions:
        known = denominators.get(region.candidate_id)
        if (
            known is not None
            and region.retained_true is not None
            and region.retained_true > known
        ):
            raise ValueError("retained support exceeds the paired truth denominator")


def _index_decisions[DecisionT: _PairedDecision](
    index: dict[str, ForegroundQuery], decisions: list[DecisionT]
) -> dict[str, dict[str, DecisionT]]:
    found: dict[str, dict[str, DecisionT]] = defaultdict(dict)
    for decision in decisions:
        if decision.query_id not in index:
            raise ValueError("decision outside manifest")
        decision.validate_query(index[decision.query_id])
        methods = found[decision.query_id]
        if decision.method in methods:
            raise ValueError("duplicate method decision")
        methods[decision.method] = decision
    return found


def _validate_truth(query: ForegroundQuery, label: ROILabel | None) -> None:
    if query.data_kind == "synthetic" and (
        label is None
        or label.provenance != "synthetic"
        or query.annotation_provenance != "synthetic"
    ):
        raise ValueError("synthetic controls need independently generated truth")
    if query.data_kind == "physical" and (
        query.annotation_provenance == "synthetic"
        or (label is not None and label.provenance == "synthetic")
    ):
        raise ValueError("physical records cannot carry synthetic truth")
    if label is not None:
        label.validate_query(query)


def _index_study_rows[DecisionT: _PairedDecision](
    queries: list[ForegroundQuery],
    decisions: list[DecisionT],
    labels: list[ROILabel] | None,
    *,
    methods_in_study: tuple[str, ...],
    primary: tuple[str, ...],
    validate_stages: Callable[[dict[str, DecisionT]], None],
    baseline_method: str = "baseline",
) -> list[_StudyRow[DecisionT]]:
    index = {query.query_id: query for query in queries}
    if not queries or len(index) != len(queries):
        raise ValueError("empty manifest or duplicate query ID")
    found = _index_decisions(index, decisions)
    labels_by_id = {label.query_id: label for label in labels or []}
    if len(labels_by_id) != len(labels or []) or labels_by_id.keys() - index.keys():
        raise ValueError("duplicate or out-of-manifest label")
    rows = []
    for query in queries:
        methods = found[query.query_id]
        synthetic = query.data_kind == "synthetic"
        if methods.keys() != set(methods_in_study if synthetic else primary):
            raise ValueError("method coverage differs from the manifest cohort")
        label = labels_by_id.get(query.query_id)
        _validate_truth(query, label)
        validate_stages(methods)
        rows.append(_StudyRow(query, methods, label))
    _disjoint_splits(
        [
            _Row(
                row.query,
                {"detector": row.decisions[baseline_method].as_baseline()},
                row.label,
            )
            for row in rows
        ]
    )
    return rows


def _synthetic_coverage[DecisionT: _Decision](
    rows: list[_StudyRow[DecisionT]], method: str, ious: list[float]
) -> dict[str, object]:
    synthetic = [row for row in rows if row.query.data_kind == "synthetic"]
    region_count = sum(
        len(row.query.available_candidates("detector"))
        + (row.query.reference_detector_roi is not None)
        for row in synthetic
    )
    pairs: list[tuple[int, int]] = []
    for row in synthetic:
        known = {
            region.candidate_id: region.truth_supported
            for decision in row.decisions.values()
            for region in decision.regions
            if region.truth_supported is not None
        }
        pairs.extend(
            (region.retained_true or 0, known[region.candidate_id])
            for region in row.decisions[method].regions
            if region.candidate_id in known
        )
    support_count = sum(support for _, support in pairs)
    return {
        "synthetic_detector_regions": region_count,
        "mean_iou_all_detector_regions": sum(ious) / region_count
        if region_count
        else None,
        "known_truth_regions": len(pairs),
        "known_truth_supported": support_count if pairs else None,
        "feature_recall_known_truth_regions": _rate(
            sum(retained for retained, _ in pairs), support_count
        ),
    }


def _quality_summary[DecisionT: _Decision](
    rows: list[_StudyRow[DecisionT]], method: str
) -> dict[str, object]:
    regions = [item for row in rows for item in row.decisions[method].regions]
    values = [item.iou for item in regions if item.iou is not None]
    true = sum(item.retained_true or 0 for item in regions)
    false = sum(item.retained_false or 0 for item in regions)
    measured = [item for item in regions if item.truth_supported is not None]
    supported = sum(item.truth_supported or 0 for item in measured)
    retained = sum(item.retained_true or 0 for item in measured)
    conditional_recall = _rate(retained, supported)
    return {
        "regions": len(regions),
        "available_regions": sum(item.mask_source != "unavailable" for item in regions),
        "mask_source_counts": dict(Counter(item.mask_source for item in regions)),
        "iou": _elapsed_summary(values),
        "mean_iou_available": mean(values) if values else None,
        "retained_true": true if values else None,
        "retained_false": false if values else None,
        "feature_precision": _rate(true, true + false),
        "support_denominator_regions": len(measured),
        "truth_supported": supported if measured else None,
        "feature_recall": conditional_recall,
        "feature_recall_conditional": conditional_recall,
        **_synthetic_coverage(rows, method, values),
    }


def _outcomes[DecisionT: _PairedDecision](
    rows: list[_StudyRow[DecisionT]], method: str, *, baseline_method: str = "baseline"
) -> dict[str, object] | None:
    if not rows:
        return None
    labels = [row.label for row in rows if row.label is not None]
    outcomes = [
        _outcome(row.decisions[method].as_baseline(), row.label)
        for row in rows
        if row.label is not None
    ]
    baseline = [
        _outcome(row.decisions[baseline_method].as_baseline(), row.label)
        for row in rows
        if row.label is not None
    ]
    counts = Counter(outcomes)
    present = sum(label.truth == "present" for label in labels)
    gained = sum(
        old != "correct" and new == "correct"
        for old, new in zip(baseline, outcomes, strict=True)
    )
    lost = sum(
        old == "correct" and new != "correct"
        for old, new in zip(baseline, outcomes, strict=True)
    )
    return {
        "labelled_queries": len(labels),
        "present_queries": present,
        "correct": counts["correct"],
        "false_selections": counts["wrong"] + counts["unjustified"],
        "wrong": counts["wrong"],
        "unjustified": counts["unjustified"],
        "abstain": counts["abstain"],
        "recovery_rate_present": _rate(counts["correct"], present),
        "gained_over_baseline": gained,
        "lost_to_baseline": lost,
        "net_gain_rate_present": _rate(gained - lost, present),
    }


def _study_summary[DecisionT: _Decision](
    rows: list[_StudyRow[DecisionT]],
    methods: tuple[str, ...],
    stage: str,
    invoked: Callable[[DecisionT], bool],
) -> dict[str, object]:
    results = {}
    for method in methods:
        cohort = [row for row in rows if method in row.decisions]
        if not cohort:
            continue
        decisions = [row.decisions[method] for row in cohort]
        invocations = sum(invoked(item) for item in decisions)
        results[method] = {
            "queries": len(cohort),
            "status_counts": dict(Counter(item.status for item in decisions)),
            "selections": sum(item.candidate_id is not None for item in decisions),
            f"{stage}_invocations": invocations,
            f"{stage}_invocation_rate": _rate(invocations, len(cohort)),
            "elapsed_ms": _elapsed_summary([item.elapsed_ms for item in decisions]),
            "paired_delta_elapsed_ms_to_baseline": _elapsed_summary(
                [
                    row.decisions[method].elapsed_ms
                    - row.decisions["baseline"].elapsed_ms
                    for row in cohort
                ]
            ),
            f"paired_delta_elapsed_ms_to_{stage}": _elapsed_summary(
                [
                    row.decisions[method].elapsed_ms - row.decisions[stage].elapsed_ms
                    for row in cohort
                ]
            ),
            "quality": _quality_summary(cohort, method),
            "synthetic": _outcomes(
                [row for row in cohort if row.query.data_kind == "synthetic"], method
            ),
            "physical": _outcomes(
                [row for row in cohort if row.physical_truth], method
            ),
        }
    return {
        "queries": len(rows),
        "physical_identity_truth_available": any(row.physical_truth for row in rows),
        "methods": results,
    }


def _qualification[DecisionT: _Decision](
    rows: list[_StudyRow[DecisionT]],
) -> dict[str, object]:
    result = _paired_qualification(
        [row for row in rows if row.query.split == "dev"],
        [row for row in rows if row.query.split == "test"],
    )
    result["selective_recovery_rate_present"] = result.pop(
        "automatic_recovery_rate_present"
    )
    result["selective_false_selections"] = result.pop("automatic_false_selections")
    return result


def evaluate_mask_study(
    queries: list[ForegroundQuery],
    decisions: list[MaskDecision],
    labels: list[ROILabel] | None = None,
) -> dict[str, object]:
    """Evaluate aligned stage decisions without consulting mask or image payloads."""
    rows = _index_study_rows(
        queries,
        decisions,
        labels,
        methods_in_study=METHODS,
        primary=PRIMARY,
        validate_stages=_validate_stages,
    )
    return _study_report(
        rows, METHODS, "refined", lambda decision: decision.refined_invoked
    )


def _study_report[DecisionT: _Decision](
    rows: list[_StudyRow[DecisionT]],
    methods: tuple[str, ...],
    stage: str,
    invoked: Callable[[DecisionT], bool],
) -> dict[str, object]:
    report = _group_report(
        rows, methods, lambda group: _study_summary(group, methods, stage, invoked)
    )
    report["qualification"] = _qualification(rows)
    return report


def _group_report[DecisionT: _PairedDecision](
    rows: list[_StudyRow[DecisionT]],
    methods: tuple[str, ...],
    summarize: Callable[[list[_StudyRow[DecisionT]]], dict[str, object]],
) -> dict[str, object]:
    splits: dict[str, list[_StudyRow[DecisionT]]] = defaultdict(list)
    for row in rows:
        splits[row.query.split].append(row)
    summaries = {}
    for split, group in sorted(splits.items()):
        strata: dict[str, list[_StudyRow[DecisionT]]] = defaultdict(list)
        for row in group:
            strata[row.query.control_stratum].append(row)
        summaries[split] = {
            **summarize(group),
            "control_strata": {
                key: summarize(items) for key, items in sorted(strata.items())
            },
        }
    return {
        "version": 1,
        "methods": [
            method for method in methods if any(method in row.decisions for row in rows)
        ],
        "physical_identity_truth_available": any(row.physical_truth for row in rows),
        "splits": summaries,
    }


def _study_cli[DecisionT: V1](
    argv: list[str] | None,
    *,
    description: str | None,
    study: str,
    model: type[DecisionT],
    evaluate: Callable[
        [list[ForegroundQuery], list[DecisionT], list[ROILabel] | None],
        dict[str, object],
    ],
) -> int:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--root", type=Path, help="Additional trusted evidence directory"
    )
    parser.add_argument("--queries", required=True, type=Path)
    parser.add_argument("--decisions", required=True, type=Path)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--output", type=Path, help="Create a new report file")
    args = parser.parse_args(argv)
    try:
        queries = _load(args.queries, ForegroundQuery, args.root)
        decisions = _load(args.decisions, model, args.root)
        labels = _load(args.labels, ROILabel, args.root) if args.labels else None
        report = evaluate(queries, decisions, labels)
        rendered = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    except (OSError, ValueError):
        print(f"Invalid {study} study inputs.", file=sys.stderr)
        return 2
    if args.output:
        try:
            write_new_report(args.output, rendered, args.root)
        except (OSError, ValueError):
            print(
                f"Cannot write {study} study report to {str(args.output)!r}.",
                file=sys.stderr,
            )
            return 2
    else:
        print(rendered, end="")
    return 0


def main(argv: list[str] | None = None) -> int:
    return _study_cli(
        argv,
        description=__doc__,
        study="mask",
        model=MaskDecision,
        evaluate=evaluate_mask_study,
    )


if __name__ == "__main__":
    sys.exit(main())
