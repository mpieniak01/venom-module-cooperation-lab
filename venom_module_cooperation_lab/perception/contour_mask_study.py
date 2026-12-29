"""Independent offline V19 contour-recovery and cross-view stability evaluation."""

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
from typing import Literal, Self

from pydantic import model_validator

from ..language.research_cli import write_new_report
from . import V1, Id
from .adaptive_mask_study import (
    MIN_QUALIFYING_IOU,
    Fraction,
    _by_region,
    _identity_comparison,
    _mask_quality,
    _recovery_summary,
    _RecoveryDecision,
    _validate_pair,
    _validate_recovery,
)
from .contrastive_study import _method_summary, _veto_summary
from .foreground_roi import ForegroundQuery
from .identity import _elapsed_summary, _load, _rate
from .mask_study import _group_report, _index_study_rows, _StudyRow
from .paired_roi import ROILabel

Method = Literal["v18_local", "v18_selective", "v19_local", "v19_selective", "oracle"]
PRIMARY: tuple[Method, ...] = (
    "v18_local",
    "v18_selective",
    "v19_local",
    "v19_selective",
)
METHODS: tuple[Method, ...] = (*PRIMARY, "oracle")
LOCAL_METHODS = {"v18_local", "v19_local"}
PairStatus = Literal["consistent", "inconsistent", "unavailable"]
PairTruth = Literal["same", "different", "ambiguous"]
MIN_CONTOUR_STABILITY = 0.72
MIN_PAIR_STABILITY = 0.65
PAIR_STATUSES: tuple[PairStatus, ...] = ("consistent", "inconsistent", "unavailable")


class ContourMaskDecision(_RecoveryDecision):
    method: Method
    local_methods = LOCAL_METHODS
    context_methods = {"v18_selective", "v19_selective", "oracle"}


class StabilityPair(V1):
    query_id: Id
    candidate_id: Id
    truth: PairTruth | None
    v18_status: PairStatus
    v18_score: Fraction | None
    v19_status: PairStatus
    v19_score: Fraction | None
    reference_contour_stability: Fraction | None
    candidate_contour_stability: Fraction | None
    context_supported: bool
    veto_applied: bool

    @model_validator(mode="after")
    def check_scores(self) -> Self:
        for status, score in (self.before, self.after):
            if score is None:
                expected = "unavailable"
            elif score >= MIN_PAIR_STABILITY:
                expected = "consistent"
            else:
                expected = "inconsistent"
            if expected != status:
                raise ValueError(
                    "pair status disagrees with score and stability threshold"
                )
        if self.veto_applied and (
            not self.context_supported or self.v19_status != "inconsistent"
        ):
            raise ValueError(
                "shape veto requires context support and explicit inconsistency"
            )
        return self

    @property
    def before(self) -> tuple[PairStatus, float | None]:
        return self.v18_status, self.v18_score

    @property
    def after(self) -> tuple[PairStatus, float | None]:
        return self.v19_status, self.v19_score


def _validate_stages(methods: dict[str, ContourMaskDecision]) -> None:
    for previous, current in (
        ("v18_local", "v18_selective"),
        ("v19_local", "v19_selective"),
    ):
        _validate_pair(methods[previous], methods[current])
    before, after = (_by_region(methods["v18_local"]), _by_region(methods["v19_local"]))
    if before.keys() != after.keys():
        raise ValueError("V18 and V19 must process the same detector regions")
    if not before and len({decision.status for decision in methods.values()}) != 1:
        raise ValueError("all methods must agree on an early detector stop")
    for candidate_id, previous_region in before.items():
        _validate_recovery(
            previous_region,
            after[candidate_id],
            previous_stage="V18",
            stage="V19",
            attempt="a contour attempt",
        )
    if "oracle" in methods:
        oracle = _by_region(methods["oracle"])
        if before.keys() != oracle.keys() or any(
            region.truth_available != oracle[candidate_id].truth_available
            for candidate_id, region in before.items()
        ):
            raise ValueError("generator truth must cover the same declared mask cohort")
    if all(
        region.mask_digest == after[cid].mask_digest for cid, region in before.items()
    ):
        old, new = methods["v18_local"], methods["v19_local"]
        if (old.status, old.candidate_id) != (new.status, new.candidate_id):
            raise ValueError("unchanged masks must preserve local selection")
        old, new = methods["v18_selective"], methods["v19_selective"]
        if (old.status, old.candidate_id) != (new.status, new.candidate_id):
            raise ValueError("unchanged masks must preserve the full-context selection")


def _pair_truth(
    row: _StudyRow[ContourMaskDecision], candidate_id: str
) -> PairTruth | None:
    label = row.label
    if row.query.data_kind == "physical" or label is None:
        return None
    if label.truth == "absent":
        return "different"
    if label.truth == "present" and label.target_candidate_id is not None:
        return "same" if candidate_id == label.target_candidate_id else "different"
    return "ambiguous"


def _validate_contour_scores(
    row: _StudyRow[ContourMaskDecision], pairs: list[StabilityPair]
) -> None:
    regions = _by_region(row.decisions["v19_local"])
    if not regions:
        return
    reference_scores = {pair.reference_contour_stability for pair in pairs}
    if len(reference_scores) != 1:
        raise ValueError("reference contour stability differs between candidate pairs")
    scores: dict[str | None, float | None] = {
        None: reference_scores.pop(),
        **{pair.candidate_id: pair.candidate_contour_stability for pair in pairs},
    }
    for candidate_id, region in regions.items():
        score = scores[candidate_id]
        if score is not None and not region.fallback_attempted:
            raise ValueError("contour stability requires an accounted contour attempt")
        if region.recovered and (score is None or score < MIN_CONTOUR_STABILITY):
            raise ValueError(
                "newly estimated contour requires stable perturbation agreement"
            )


def _validate_pair_evidence(
    row: _StudyRow[ContourMaskDecision], pair: StabilityPair
) -> None:
    if pair.truth != _pair_truth(row, pair.candidate_id):
        raise ValueError("pair truth must agree with the independent identity label")
    before, after = (
        _by_region(row.decisions["v18_local"]),
        _by_region(row.decisions["v19_local"]),
    )
    ids = (None, pair.candidate_id)
    for regions, (status, score) in ((before, pair.before), (after, pair.after)):
        if status != "unavailable" and any(
            regions[cid].status != "estimated" for cid in ids
        ):
            raise ValueError("shape comparison needs a mask in both views")
        if (
            status != "unavailable"
            and regions[None].mask_digest == regions[pair.candidate_id].mask_digest
            and (score is None or score < 1.0)
        ):
            raise ValueError("identical comparable masks must agree exactly")
    if (
        all(before[cid].mask_digest == after[cid].mask_digest for cid in ids)
        and pair.before != pair.after
    ):
        raise ValueError("unchanged pair masks must preserve shape comparison")


def _validate_context_shape_veto(
    row: _StudyRow[ContourMaskDecision], pairs: list[StabilityPair]
) -> None:
    local = row.decisions["v19_local"]
    before = row.decisions["v18_selective"]
    final = row.decisions["v19_selective"]
    context_supported = [pair for pair in pairs if pair.context_supported]
    if len(context_supported) > 1 or any(
        pair.candidate_id != local.candidate_id for pair in context_supported
    ):
        raise ValueError(
            "full context cannot promote or change the unique local proposal"
        )
    for pair in pairs:
        expected_veto = (
            pair.context_supported
            and pair.v19_status == "inconsistent"
            and pair.candidate_id != before.candidate_id
        )
        if pair.veto_applied != expected_veto:
            raise ValueError(
                "shape veto disagrees with the frozen policy for new proposals"
            )
    expected_selection = next(
        (pair.candidate_id for pair in context_supported if not pair.veto_applied), None
    )
    if final.candidate_id != expected_selection:
        raise ValueError(
            "final selection must reproduce the full-context result and shape veto"
        )
    if (
        any(pair.veto_applied for pair in pairs)
        and final.status != "insufficient_evidence"
    ):
        raise ValueError("shape veto must result in insufficient evidence")


def _index_pairs(
    rows: list[_StudyRow[ContourMaskDecision]],
    pairs: list[StabilityPair],
) -> dict[str, list[StabilityPair]]:
    query_ids = {row.query.query_id for row in rows}
    found: dict[str, list[StabilityPair]] = defaultdict(list)
    for pair in pairs:
        if pair.query_id not in query_ids:
            raise ValueError("stability pair outside manifest")
        found[pair.query_id].append(pair)
    for row in rows:
        cohort = found[row.query.query_id]
        expected = set(_by_region(row.decisions["v19_local"])) - {None}
        ids = {pair.candidate_id for pair in cohort}
        if ids != expected or len(ids) != len(cohort):
            raise ValueError(
                "stability pairs must uniquely cover the processed detector cohort"
            )
        _validate_contour_scores(row, cohort)
        for pair in cohort:
            _validate_pair_evidence(row, pair)
        _validate_context_shape_veto(row, cohort)
    return found


def _shape_counts(pairs: list[StabilityPair], method: str) -> dict[str, object]:
    outcomes = [pair.before if method == "v18" else pair.after for pair in pairs]
    counts = Counter(status for status, _ in outcomes)
    measured = [score for _, score in outcomes if score is not None]
    return {
        "pairs": len(pairs),
        "status_counts": {status: counts[status] for status in PAIR_STATUSES},
        "comparable_pairs": len(measured),
        "availability_rate": _rate(len(measured), len(pairs)),
        "consistency_rate_comparable": _rate(counts["consistent"], len(measured)),
        "consistency_rate_all": _rate(counts["consistent"], len(pairs)),
        "mean_stability_score": mean(measured) if measured else None,
    }


def _shape_method(pairs: list[StabilityPair], method: str) -> dict[str, object]:
    same = [pair for pair in pairs if pair.truth == "same"]
    different = [pair for pair in pairs if pair.truth == "different"]
    same_report = _shape_counts(same, method)
    different_report = _shape_counts(different, method)
    known = [
        (pair.truth, (pair.before if method == "v18" else pair.after)[0])
        for pair in same + different
    ]
    correct = sum(
        (truth, status) in {("same", "consistent"), ("different", "inconsistent")}
        for truth, status in known
    )
    comparable = sum(status != "unavailable" for _, status in known)
    return {
        **_shape_counts(pairs, method),
        "same": same_report,
        "different": different_report,
        "ambiguous_truth_pairs": sum(pair.truth == "ambiguous" for pair in pairs),
        "unlabelled_pairs": sum(pair.truth is None for pair in pairs),
        "labelled_comparable_pairs": comparable,
        "shape_classification_accuracy_comparable": _rate(correct, comparable),
        "false_consistency_rate_different_comparable": different_report[
            "consistency_rate_comparable"
        ],
        "false_consistency_rate_different_all": different_report[
            "consistency_rate_all"
        ],
    }


def _paired_shape_change(pairs: list[StabilityPair]) -> dict[str, object]:
    return {
        "pairs": len(pairs),
        "newly_comparable": sum(
            pair.v18_status == "unavailable" and pair.v19_status != "unavailable"
            for pair in pairs
        ),
        "lost_comparability": sum(
            pair.v18_status != "unavailable" and pair.v19_status == "unavailable"
            for pair in pairs
        ),
        "newly_consistent": sum(
            pair.v18_status != "consistent" and pair.v19_status == "consistent"
            for pair in pairs
        ),
        "lost_consistency": sum(
            pair.v18_status == "consistent" and pair.v19_status != "consistent"
            for pair in pairs
        ),
        "paired_score_delta": _elapsed_summary(
            [
                pair.v19_score - pair.v18_score
                for pair in pairs
                if pair.v18_score is not None and pair.v19_score is not None
            ]
        ),
    }


def _shape_summary(pairs: list[StabilityPair]) -> dict[str, object]:
    vetoed = [pair for pair in pairs if pair.veto_applied]
    known_pair_truth = any(pair.truth in {"same", "different"} for pair in pairs)
    return {
        "minimum_pair_stability": MIN_PAIR_STABILITY,
        "v18": _shape_method(pairs, "v18"),
        "v19": _shape_method(pairs, "v19"),
        "paired_all": _paired_shape_change(pairs),
        "paired_same": _paired_shape_change(
            [pair for pair in pairs if pair.truth == "same"]
        ),
        "paired_different": _paired_shape_change(
            [pair for pair in pairs if pair.truth == "different"]
        ),
        "shape_veto": {
            "full_context_accepted": sum(pair.context_supported for pair in pairs),
            "vetoed_new_proposals": len(vetoed),
            "correct_context_candidates_vetoed": sum(
                pair.truth == "same" for pair in vetoed
            )
            if known_pair_truth
            else None,
            "different_context_candidates_vetoed": sum(
                pair.truth == "different" for pair in vetoed
            )
            if known_pair_truth
            else None,
            "ambiguous_or_unlabelled_candidates_vetoed": sum(
                pair.truth in {None, "ambiguous"} for pair in vetoed
            ),
        },
    }


def _contour_summary(pairs: list[StabilityPair]) -> dict[str, object]:
    unique = {
        (pair.query_id, candidate_id): score
        for pair in pairs
        for candidate_id, score in (
            (None, pair.reference_contour_stability),
            (pair.candidate_id, pair.candidate_contour_stability),
        )
        if score is not None
    }
    return {
        "minimum_contour_stability": MIN_CONTOUR_STABILITY,
        "measured_regions": len(unique),
        "score": _elapsed_summary(list(unique.values())),
        "mean_score": mean(unique.values()) if unique else None,
    }


def _summary(
    rows: list[_StudyRow[ContourMaskDecision]], pairs: list[StabilityPair]
) -> dict[str, object]:
    methods = {}
    for method in METHODS:
        cohort = [row for row in rows if method in row.decisions]
        if not cohort:
            continue
        baseline = "v18_local" if method in LOCAL_METHODS else "v18_selective"
        methods[method] = {
            "baseline_method": baseline,
            **_method_summary(cohort, method, baseline_method=baseline),
            "mask_quality": _mask_quality([row.decisions[method] for row in cohort]),
        }
    return {
        "queries": len(rows),
        "physical_identity_truth_available": any(row.physical_truth for row in rows),
        "qualifying_iou_threshold": MIN_QUALIFYING_IOU,
        "methods": methods,
        "contour_recovery": _recovery_summary(
            rows, baseline="v18_local", method="v19_local", stage="contour"
        ),
        "contour_stability": _contour_summary(pairs),
        "cross_view_stability": _shape_summary(pairs),
        "paired_local_identity_comparison": _identity_comparison(
            rows, "v18_local", "v19_local"
        ),
        "paired_selective_identity_comparison": _identity_comparison(
            rows, "v18_selective", "v19_selective"
        ),
        "v18_context_comparison": _veto_summary(rows, "v18_local", "v18_selective"),
        "v19_context_and_shape_comparison": _veto_summary(
            rows, "v19_local", "v19_selective"
        ),
    }


def evaluate_contour_mask_study(
    queries: list[ForegroundQuery],
    decisions: list[ContourMaskDecision],
    pairs: list[StabilityPair],
    labels: list[ROILabel] | None = None,
) -> dict[str, object]:
    """Evaluate frozen detector cohorts, mask lineage and cross-view evidence."""
    rows = _index_study_rows(
        queries,
        decisions,
        labels,
        methods_in_study=METHODS,
        primary=PRIMARY,
        validate_stages=_validate_stages,
        baseline_method="v18_local",
    )
    indexed = _index_pairs(rows, pairs)

    def summarize(group: list[_StudyRow[ContourMaskDecision]]) -> dict[str, object]:
        return _summary(
            group, [pair for row in group for pair in indexed[row.query.query_id]]
        )

    return _group_report(rows, METHODS, summarize)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, help="Additional trusted evidence directory"
    )
    parser.add_argument("--queries", type=Path, required=True)
    parser.add_argument("--decisions", type=Path, required=True)
    parser.add_argument("--stability-pairs", type=Path, required=True)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--output", type=Path, help="Create a new report file")
    args = parser.parse_args(argv)
    try:
        report = evaluate_contour_mask_study(
            _load(args.queries, ForegroundQuery, args.root),
            _load(args.decisions, ContourMaskDecision, args.root),
            _load(args.stability_pairs, StabilityPair, args.root),
            _load(args.labels, ROILabel, args.root) if args.labels else None,
        )
        rendered = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    except (OSError, ValueError):
        print("Invalid contour mask study inputs.", file=sys.stderr)
        return 2
    if args.output:
        try:
            write_new_report(args.output, rendered, args.root)
        except (OSError, ValueError):
            print("Cannot write contour mask study report.", file=sys.stderr)
            return 2
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
