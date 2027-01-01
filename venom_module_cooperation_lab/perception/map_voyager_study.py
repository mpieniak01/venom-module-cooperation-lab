"""Causal M09 replay of a frozen Voyager baseline and qualified spatial evidence."""

import argparse
import json
import sys
from collections import defaultdict
from decimal import Decimal
from math import fsum
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, ValidationError, model_validator

from ..language.research_cli import limited, write_new_report
from . import V1, Id, NonNegative, Record
from .geometry_study import (
    Digest,
    Partition,
    SpatialSession,
    StudyOrigin,
    _load_rows,
    _verify_digest,
)

# Keep Vision source IDs unchanged across M07, M08 and M09.
# Source capability is independent of the actual RGB/IR ablation input.
Source = Literal["h40", "quest", "usb", "rgbd", "rider", "loona", "xiaomi"]
Modality = Literal["rgb", "ir", "rgb_ir"]
Variant = Literal["A", "B", "C", "D"]
Score = Annotated[float, Field(ge=0, le=1)]


class CatalogFreeze(Record):
    snapshot_sha256: Digest
    mapping_version: Id
    policy_sha256: Digest
    max_placement_age_ms: Annotated[float, Field(gt=0)]


class CatalogPlacement(Record):
    candidate_id: Id  # anonymous campaign ID; never a human-readable object name
    category_id: Id
    object_revision: Annotated[int, Field(ge=1)]
    placement_sha256: Digest | None
    mobility: Literal["fixed", "movable", "unknown"]
    recorded_ms: NonNegative


class CatalogSnapshot(V1):
    mapping_version: Id
    placements: tuple[CatalogPlacement, ...]

    @model_validator(mode="after")
    def unique_candidates(self):
        if len({item.candidate_id for item in self.placements}) != len(self.placements):
            raise ValueError("duplicate catalog candidate")
        return self


class Manifest(V1):
    origin: StudyOrigin
    baseline_sha256: Digest
    inputs_sha256: Digest
    truth_sha256: Digest
    geometry_report_sha256: Digest
    sessions: tuple[SpatialSession, ...] = Field(min_length=1)
    qualified_maps: dict[Id, Digest]
    qualified_calibrations: dict[Source, Digest]
    qualified_sources: tuple[Source, ...]
    max_age_ms: Annotated[float, Field(gt=0)]
    max_uncertainty_m: Annotated[float, Field(gt=0)]
    ranking_bonus: Score
    # Amortized measured mapping/calibration cost per evaluated case.
    spatial_cost_ms: NonNegative
    catalog: CatalogFreeze | None = None

    @model_validator(mode="after")
    def unique_scope(self):
        if len({item.session_id for item in self.sessions}) != len(self.sessions):
            raise ValueError("duplicate study session")
        if len(set(self.qualified_sources)) != len(self.qualified_sources):
            raise ValueError("duplicate qualified source")
        if set(self.qualified_sources) != set(self.qualified_calibrations):
            raise ValueError("qualification/calibration source mismatch")
        return self


class SpatialSignal(Record):
    source: Source
    map_id: Id
    map_sha256: Digest
    calibration_sha256: Digest
    capture_sha256: Digest
    observed_ms: NonNegative
    status: Literal["compatible", "conflict", "unknown"]
    uncertainty_m: NonNegative | None
    tracking: Literal["tracked", "lost", "unknown"]
    placement_sha256: Digest | None = None


class Candidate(Record):
    candidate_id: Id
    appearance_score: Score
    eligible: bool
    spatial: SpatialSignal | None = None
    catalog: CatalogPlacement | None = None


class View(Record):
    source: Source
    expected_utility: Score
    capture_sha256: Digest
    observed_ms: NonNegative
    total_cost_ms: NonNegative
    candidates: tuple[Candidate, ...]


class AssistedDecision(Record):
    candidate_id: Id | None
    observed_ms: NonNegative
    cost_ms: NonNegative


class Input(V1):
    session_id: Id
    case_id: Id
    modality: Modality
    capture_sha256: Digest
    decision_ms: NonNegative
    deadline_ms: NonNegative
    baseline_id: Id | None
    baseline_cost_ms: NonNegative
    spatial_path_cost_ms: NonNegative
    candidates: tuple[Candidate, ...]
    views: tuple[View, ...] = ()
    source: Source | None = None
    observed_category_id: Id | None = None
    manual_link: AssistedDecision | None = None
    oracle: AssistedDecision | None = None

    @model_validator(mode="after")
    def causal(self):
        if self.deadline_ms < self.decision_ms:
            raise ValueError("inverted decision deadline")
        if self.baseline_id not in {
            None,
            *(item.candidate_id for item in self.candidates if item.eligible),
        }:
            raise ValueError("baseline identity outside eligible candidates")
        _check_candidates(
            self.candidates, self.capture_sha256, self.decision_ms, self.source
        )
        if len({view.source for view in self.views}) != len(self.views):
            raise ValueError("duplicate available view")
        for assistance in (self.manual_link, self.oracle):
            if assistance is not None and assistance.observed_ms > self.deadline_ms:
                raise ValueError("assisted decision outside causal window")
        for view in self.views:
            if not self.decision_ms < view.observed_ms <= self.deadline_ms:
                raise ValueError("next view outside causal window")
            _check_candidates(
                view.candidates, view.capture_sha256, view.observed_ms, view.source
            )
        return self


def _check_candidates(
    candidates: tuple[Candidate, ...],
    capture: str,
    now: float,
    source: Source | None = None,
) -> None:
    if len({item.candidate_id for item in candidates}) != len(candidates):
        raise ValueError("duplicate candidate identity")
    for item in candidates:
        signal = item.spatial
        if item.catalog and (
            item.catalog.candidate_id != item.candidate_id
            or item.catalog.recorded_ms > now
        ):
            raise ValueError(
                "catalog candidate from another identity or future observation"
            )
        if signal and (signal.capture_sha256 != capture or signal.observed_ms > now):
            raise ValueError("spatial evidence from another or future capture")
        if signal and source is not None and signal.source != source:
            raise ValueError("spatial evidence from another sensor")


class Baseline(V1):
    session_id: Id
    case_id: Id
    modality: Modality
    capture_sha256: Digest
    candidate_id: Id | None
    cost_ms: NonNegative


class Truth(V1):
    session_id: Id
    case_id: Id
    modality: Modality
    capture_sha256: Digest
    physical_id: Id | None
    resolvable: bool

    @model_validator(mode="after")
    def truth_status(self):
        if self.resolvable != (self.physical_id is not None):
            raise ValueError("ambiguous or negative case cannot assign an identity")
        return self


class Decision(Record):
    candidate_id: Id | None
    cost_ms: NonNegative
    selected_source: Source | None = None


def _spatial(manifest: Manifest, candidate: Candidate, now: float) -> str:
    signal = candidate.spatial
    if (
        signal is None
        or signal.tracking != "tracked"
        or signal.source not in manifest.qualified_sources
        or manifest.qualified_maps.get(signal.map_id) != signal.map_sha256
        or manifest.qualified_calibrations.get(signal.source)
        != signal.calibration_sha256
        or now - signal.observed_ms > manifest.max_age_ms
        or signal.uncertainty_m is None
        or signal.uncertainty_m > manifest.max_uncertainty_m
    ):
        return "unknown"
    if manifest.catalog:
        placement = candidate.catalog
        if (
            placement is None
            or placement.placement_sha256 is None
            or placement.placement_sha256 != signal.placement_sha256
            or now - placement.recorded_ms > manifest.catalog.max_placement_age_ms
            or (signal.status == "conflict" and placement.mobility != "fixed")
        ):
            return "unknown"
    return signal.status


def _rank(
    manifest: Manifest,
    candidates: tuple[Candidate, ...],
    now: float,
    veto: bool,
    baseline: str | None,
) -> str | None:
    ranked = []
    signals = []
    for item in candidates:
        if not item.eligible:
            continue
        signal = _spatial(manifest, item, now)
        signals.append(signal)
        if veto and signal == "conflict":
            continue
        score = item.appearance_score + (
            manifest.ranking_bonus if signal == "compatible" else 0
        )
        ranked.append((score, item.candidate_id))
    # Missing evidence must preserve the baseline; no new identity without
    # a qualified spatial support signal.
    if not any(signal != "unknown" for signal in signals):
        return baseline
    ranked.sort(key=lambda item: (-item[0], item[1]))
    if not ranked:
        return None
    best, identity = ranked[0]
    if len(ranked) > 1 and ranked[1][0] == best:
        return None
    if identity == baseline:
        return identity
    selected = next(item for item in candidates if item.candidate_id == identity)
    return identity if _spatial(manifest, selected, now) == "compatible" else None


def replay(manifest: Manifest, row: Input) -> dict[Variant, Decision]:
    cost = row.spatial_path_cost_ms + manifest.spatial_cost_ms
    a = Decision(candidate_id=row.baseline_id, cost_ms=row.baseline_cost_ms)
    b = Decision(
        candidate_id=_rank(
            manifest, row.candidates, row.decision_ms, False, row.baseline_id
        ),
        cost_ms=cost,
    )
    c = Decision(
        candidate_id=_rank(
            manifest, row.candidates, row.decision_ms, True, row.baseline_id
        ),
        cost_ms=cost,
    )
    # Choose the next existing sensor by pre-observation utility, then consult
    # only its frozen acquired outcome. No use of truth or future results to rank views.
    views = sorted(
        (
            view
            for view in row.views
            if view.source in manifest.qualified_sources and view.expected_utility > 0
        ),
        key=lambda view: (-view.expected_utility, view.source),
    )
    d = c
    if c.candidate_id is None and views:
        view = views[0]
        d = Decision(
            candidate_id=_rank(manifest, view.candidates, view.observed_ms, True, None),
            cost_ms=cost + view.total_cost_ms,
            selected_source=view.source,
        )
    return {"A": a, "B": b, "C": c, "D": d}


def _key(row: Input | Truth | Baseline) -> tuple[str, str, Modality]:
    return row.session_id, row.case_id, row.modality


def _summarize(rows: list[tuple[Input, Truth, dict[Variant, Decision]]]) -> dict:
    report = {}
    positive = sum(truth.resolvable for _, truth, _ in rows)
    for variant in ("A", "B", "C", "D"):
        correct = wrong = abstained = new_wrong = regressed = 0
        costs = []
        for _, truth, decisions in rows:
            decision = decisions[variant]
            baseline = decisions["A"]
            good = truth.resolvable and decision.candidate_id == truth.physical_id
            base_good = truth.resolvable and baseline.candidate_id == truth.physical_id
            bad = decision.candidate_id is not None and not good
            base_bad = baseline.candidate_id is not None and not base_good
            correct += good
            wrong += bad
            abstained += decision.candidate_id is None
            new_wrong += bad and (
                not base_bad or decision.candidate_id != baseline.candidate_id
            )
            regressed += base_good and not good
            costs.append(decision.cost_ms)
        report[variant] = {
            "correct": correct,
            "wrong": wrong,
            "abstained": abstained,
            "new_wrong": new_wrong,
            "lost_baseline_correct": regressed,
            "positive_accuracy": correct / positive if positive else None,
            "total_cost_ms": fsum(costs),
        }
    return report


StudyRow = tuple[Input, Truth, dict[Variant, Decision]]


def _validate_catalog_snapshot(
    manifest: Manifest, inputs: list[Input], snapshot: CatalogSnapshot
) -> None:
    if (
        manifest.catalog is None
        or manifest.catalog.mapping_version != snapshot.mapping_version
    ):
        raise ValueError("catalog mapping version mismatch")
    indexed = {placement.candidate_id: placement for placement in snapshot.placements}
    for row in inputs:
        candidates = (
            *row.candidates,
            *(item for view in row.views for item in view.candidates),
        )
        for item in candidates:
            if (
                item.catalog is not None
                and indexed.get(item.candidate_id) != item.catalog
            ):
                raise ValueError("catalog placement differs from frozen snapshot")


def _catalog_only(row: Input) -> str | None:
    if row.observed_category_id is None or row.observed_category_id == "unknown":
        return None
    matches = [
        item.candidate_id
        for item in row.candidates
        if item.eligible
        and item.catalog
        and item.catalog.category_id == row.observed_category_id
    ]
    return matches[0] if len(matches) == 1 else None


def _assisted_summary(rows: list[StudyRow]) -> dict:
    results: dict[str, dict[str, int | float | None]] = {}
    for mode in ("catalog_only", "manual_link", "oracle"):
        evaluated = correct = wrong = abstained = 0
        costs: list[float] = []
        for row, truth, _ in rows:
            if mode == "catalog_only":
                candidate_id = _catalog_only(row)
            else:
                assistance = row.manual_link if mode == "manual_link" else row.oracle
                if assistance is None:
                    continue
                candidate_id = assistance.candidate_id
                costs.append(assistance.cost_ms)
            evaluated += 1
            if candidate_id is None:
                abstained += 1
            elif truth.resolvable and candidate_id == truth.physical_id:
                correct += 1
            else:
                wrong += 1
        results[mode] = {
            "evaluated": evaluated,
            "correct": correct,
            "wrong": wrong,
            "abstained": abstained,
            "recorded_cost_ms": fsum(costs) if costs else None,
        }
    return results


def _check_capture_independence(inputs: list[Input]) -> None:
    owners: dict[str, tuple[str, str]] = {}
    for row in inputs:
        case = (row.session_id, row.case_id)
        captures = (row.capture_sha256, *(view.capture_sha256 for view in row.views))
        for capture in captures:
            if owners.setdefault(capture, case) != case:
                raise ValueError("capture reused across independent cases")


def _checked_rows(
    manifest: Manifest,
    inputs: list[Input],
    truth: list[Truth],
    baseline_rows: list[Baseline],
    partition: Partition,
) -> list[StudyRow]:
    indexed = {_key(row): row for row in inputs}
    labels = {_key(row): row for row in truth}
    baseline_by_case = {_key(row): row for row in baseline_rows}
    if (
        len(baseline_by_case) != len(baseline_rows)
        or baseline_by_case.keys() != indexed.keys()
    ):
        raise ValueError("frozen baseline case mismatch")
    scope = {item.session_id: item.partition for item in manifest.sessions}
    if (
        len(indexed) != len(inputs)
        or len(labels) != len(truth)
        or indexed.keys() != labels.keys()
    ):
        raise ValueError("input/truth case mismatch or duplicate")
    sessions = {row.session_id for row in inputs}
    if sessions != scope.keys():
        raise ValueError("frozen partition session mismatch")
    _check_capture_independence(inputs)
    rows = []
    for key in sorted(indexed):
        row, label = indexed[key], labels[key]
        frozen = baseline_by_case[key]
        if (row.capture_sha256, row.baseline_id, row.baseline_cost_ms) != (
            frozen.capture_sha256,
            frozen.candidate_id,
            frozen.cost_ms,
        ):
            raise ValueError("input baseline differs from frozen baseline")
        if row.capture_sha256 != label.capture_sha256:
            raise ValueError("truth capture mismatch")
        if scope[row.session_id] == partition:
            rows.append((row, label, replay(manifest, row)))
    return rows


def _case_counts(rows: list[StudyRow]) -> tuple[int, int, bool]:
    cases: dict[tuple[str, str], Truth] = {}
    modalities = defaultdict(set)
    for row, label, _ in rows:
        key = (row.session_id, row.case_id)
        other = cases.setdefault(key, label)
        if (other.resolvable, other.physical_id) != (
            label.resolvable,
            label.physical_id,
        ):
            raise ValueError("modality truth mismatch")
        modalities[key].add(row.modality)
    positive = sum(label.resolvable for label in cases.values())
    complete = all(values == {"rgb", "ir", "rgb_ir"} for values in modalities.values())
    return positive, len(cases) - positive, complete


def _winning_variants(stats: dict, positive: int) -> list[Variant]:
    baseline = stats["A"]
    winners: list[Variant] = []
    variants: tuple[Variant, ...] = ("B", "C", "D")
    for variant in variants:
        candidate = stats[variant]
        # Exact count arithmetic avoids cancellation at the five-point boundary.
        accuracy_gain = positive > 0 and (
            20 * (candidate["correct"] - baseline["correct"]) >= positive
        )
        baseline_cost = Decimal(str(baseline["total_cost_ms"]))
        candidate_cost = Decimal(str(candidate["total_cost_ms"]))
        cost_saving = baseline_cost > 0 and 5 * candidate_cost <= 4 * baseline_cost
        if (
            not candidate["new_wrong"]
            and not candidate["lost_baseline_correct"]
            and (accuracy_gain or cost_saving)
        ):
            winners.append(variant)
    return winners


def evaluate(
    manifest: Manifest,
    inputs: list[Input],
    truth: list[Truth],
    baseline_rows: list[Baseline],
    partition: Partition,
    geometry_pass: bool,
    catalog_snapshot: CatalogSnapshot | None = None,
) -> dict:
    if catalog_snapshot is not None:
        _validate_catalog_snapshot(manifest, inputs, catalog_snapshot)
    rows = _checked_rows(manifest, inputs, truth, baseline_rows, partition)
    by_session = defaultdict(list)
    by_modality = defaultdict(list)
    by_source = defaultdict(list)
    for entry in rows:
        row, _, _ = entry
        by_session[row.session_id].append(entry)
        by_modality[row.modality].append(entry)
        if row.source is not None:
            by_source[row.source].append(entry)
    positive, negative, complete_ablation = _case_counts(rows)
    stats = _summarize(rows)
    winners = _winning_variants(stats, sum(label.resolvable for _, label, _ in rows))
    blockers = []
    if manifest.origin != "measured" or partition != "test":
        blockers.append("measured_test_required")
    if len(by_session) < 3 or positive < 36 or negative < 18:
        blockers.append("insufficient_independent_situations")
    if (
        not geometry_pass
        or len(manifest.qualified_sources) < 2
        or not manifest.qualified_maps
    ):
        blockers.append("spatial_source_qualification_required")
    if not complete_ablation:
        blockers.append("incomplete_modality_ablation")
    if manifest.catalog and catalog_snapshot is None:
        blockers.append("catalog_snapshot_required")
    if manifest.catalog and any(row.source is None for row, _, _ in rows):
        blockers.append("missing_capture_source")
    if manifest.catalog and any(
        row.source is not None and row.source not in manifest.qualified_sources
        for row, _, _ in rows
    ):
        blockers.append("unqualified_capture_source")
    decision = "BLOCKED"
    if not blockers:
        decision = "GO" if winners else "FAIL"
    report = {
        "version": 1,
        "origin": manifest.origin,
        "partition": partition,
        "decision": decision,
        "blockers": blockers,
        "eligible_variants": winners if not blockers else [],
        "independent_cases": {
            "positive": positive,
            "negative": negative,
            "sessions": len(by_session),
        },
        "variants": stats,
        "by_session": {
            key: _summarize(value) for key, value in sorted(by_session.items())
        },
        "by_modality": {
            key: _summarize(value) for key, value in sorted(by_modality.items())
        },
        "baseline_sha256": manifest.baseline_sha256,
    }
    if manifest.catalog:
        report["catalog"] = manifest.catalog.model_dump(mode="json")
        report["assisted_comparisons"] = _assisted_summary(rows)
    if by_source or manifest.catalog:
        report["by_source"] = {
            key: _summarize(value) for key, value in sorted(by_source.items())
        }
    return report


def _geometry_qualified(manifest: Manifest, report: object) -> bool:
    if (
        not isinstance(report, dict)
        or report.get("origin") != "measured"
        or report.get("partition") != "test"
    ):
        return False
    map_id = report.get("map_id")
    if (
        not isinstance(map_id, str)
        or not report.get("map_sha256")
        or manifest.qualified_maps != {map_id: report.get("map_sha256")}
    ):
        return False
    sources = report.get("by_source")
    if (
        not isinstance(sources, dict)
        or not set(manifest.qualified_sources) <= sources.keys()
    ):
        return False
    calibrations = report.get("by_source_calibrations")
    if not isinstance(calibrations, dict):
        return False
    return all(
        calibrations.get(source) == [manifest.qualified_calibrations[source]]
        and _geometry_metrics_pass(sources[source])
        for source in manifest.qualified_sources
    )


def _metric_in_range(value: object, minimum: float, maximum: float) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and minimum <= value <= maximum
    )


def _zero_count(record: dict, key: str) -> bool:
    value = record.get(key)
    return type(value) is int and value == 0


def _geometry_metrics_pass(metrics: object) -> bool:
    if not isinstance(metrics, dict):
        return False
    zone = metrics.get("zone", {})
    relation = metrics.get("relation", {})
    if not isinstance(zone, dict) or not isinstance(relation, dict):
        return False
    position_ok = (
        _metric_in_range(metrics.get("position_p95_error_m"), 0.0, 0.15)
        and _metric_in_range(metrics.get("position_bound_coverage"), 0.9, 1.0)
        and _zero_count(metrics, "position_unverified_assertions")
    )
    zone_ok = (
        _metric_in_range(zone.get("accuracy_on_assertions"), 0.9, 1.0)
        and _metric_in_range(zone.get("coverage_on_known"), 0.8, 1.0)
        and _zero_count(zone, "wrong")
        and _zero_count(zone, "unverified_assertions")
    )
    relation_ok = _zero_count(relation, "wrong") and _zero_count(
        relation, "unverified_assertions"
    )
    return position_ok and zone_ok and relation_ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "inputs", "truth", "baseline", "geometry-report"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--catalog-snapshot", type=Path)
    parser.add_argument("--partition", choices=("dev", "test"), required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        manifest = Manifest.model_validate_json(
            limited(args.manifest, 1024**2, args.root)
        )
        inputs = limited(args.inputs, 64 * 1024**2, args.root)
        truth = limited(args.truth, 64 * 1024**2, args.root)
        _verify_digest(inputs, manifest.inputs_sha256)
        _verify_digest(truth, manifest.truth_sha256)
        baseline_data = limited(args.baseline, 32 * 1024**2, args.root)
        _verify_digest(baseline_data, manifest.baseline_sha256)
        evidence = limited(args.geometry_report, 8 * 1024**2, args.root)
        _verify_digest(evidence, manifest.geometry_report_sha256)
        geometry = json.loads(evidence)
        geometry_pass = _geometry_qualified(manifest, geometry)
        snapshot = None
        if args.catalog_snapshot:
            if manifest.catalog is None:
                raise ValueError("catalog freeze required for catalog snapshot")
            raw_snapshot = limited(args.catalog_snapshot, 16 * 1024**2, args.root)
            _verify_digest(raw_snapshot, manifest.catalog.snapshot_sha256)
            snapshot = CatalogSnapshot.model_validate_json(raw_snapshot)
        report = evaluate(
            manifest,
            _load_rows(inputs, Input),
            _load_rows(truth, Truth),
            _load_rows(baseline_data, Baseline),
            args.partition,
            geometry_pass,
            snapshot,
        )
        rendered = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
        if args.output is None:
            print(rendered, end="")
        else:
            write_new_report(args.output, rendered, args.root)
    except ValidationError:
        print("invalid study record", file=sys.stderr)
        return 2
    except (
        RecursionError,
        ValueError,
        TypeError,
        OSError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
