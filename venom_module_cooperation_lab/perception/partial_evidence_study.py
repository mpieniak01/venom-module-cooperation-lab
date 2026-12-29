"""Independent offline V20 partial-mask and foreground evidence evaluation."""

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from ..language.research_cli import write_new_report
from . import V1, Id, NonNegative
from .adaptive_mask_study import (
    MIN_QUALIFYING_IOU,
    AdaptiveMaskRegion,
    Fraction,
    _by_region,
    _identity_comparison,
    _mask_quality,
    _recovery_summary,
    _RecoveryDecision,
    _validate_pair,
    _validate_recovery,
)
from .contour_mask_study import MIN_PAIR_STABILITY, PAIR_STATUSES, PairStatus, PairTruth
from .contrastive_study import _method_summary, _veto_summary
from .foreground_roi import ForegroundQuery
from .identity import _elapsed_summary, _load, _rate
from .mask_study import _group_report, _index_study_rows, _StudyRow
from .paired_roi import ROILabel

Method = Literal["v19_local", "v19_selective", "v20_local", "v20_selective", "oracle"]
PRIMARY: tuple[Method, ...] = (
    "v19_local",
    "v19_selective",
    "v20_local",
    "v20_selective",
)
METHODS: tuple[Method, ...] = (*PRIMARY, "oracle")
LOCAL_METHODS = {"v19_local", "v20_local"}
MIN_NATIVE_SIDE = 24
SMALL_NATIVE_LIMIT = 48
MIN_PARTIAL_STABILITY = 0.72
MIN_COMPLETE_SHAPE = 0.65
MIN_PARTIAL_SHAPE = 0.60
MIN_APPEARANCE_SUPPORT = 0.65
APPEARANCE_CONFLICT = 0.35
COMPLETE_SHAPE_CONFLICT = 0.40


class PartialMaskRegion(AdaptiveMaskRegion):
    native_min_side: Annotated[int, Field(gt=0)] | None = None


class PartialMaskDecision(_RecoveryDecision):
    method: Method
    local_methods = LOCAL_METHODS
    context_methods = {"v19_selective", "v20_selective", "oracle"}
    regions: Annotated[tuple[PartialMaskRegion, ...], Field(max_length=5)]

    @model_validator(mode="after")
    def check_native_work(self) -> Self:
        if self.method.startswith("v20_"):
            for region in self.regions:
                side = region.native_min_side
                if region.fallback_attempted and (
                    side is None or side < MIN_NATIVE_SIDE
                ):
                    raise ValueError(
                        "partial attempt needs at least 24 native pixels per side"
                    )
        return self


PairReason = Literal[
    "compatible_foreground",
    "appearance_conflict",
    "shape_conflict",
    "weak_foreground_evidence",
    "inconclusive_pair",
    "invalid_or_missing_region",
]


class PartialEvidencePair(V1):
    query_id: Id
    candidate_id: Id
    truth: PairTruth | None
    v19_status: PairStatus
    v19_score: Fraction | None
    v20_status: PairStatus
    v20_shape_score: Fraction | None
    v20_appearance_score: Fraction | None
    v20_partial: bool
    v20_reason: PairReason
    reference_partial_stability: Fraction | None
    candidate_partial_stability: Fraction | None
    local_supported: bool
    context_supported: bool
    baseline_preserved: bool
    veto_applied: bool

    @model_validator(mode="after")
    def check_scores(self) -> Self:
        baseline = self.v19_score
        if baseline is None:
            expected = "unavailable"
        elif baseline >= MIN_PAIR_STABILITY:
            expected = "consistent"
        else:
            expected = "inconsistent"
        if self.v19_status != expected:
            raise ValueError("V19 status disagrees with the frozen threshold")
        self._check_v20_scores()
        return self

    def _check_v20_scores(self) -> None:
        shape, appearance = self.v20_shape_score, self.v20_appearance_score
        reason = self.v20_reason
        if shape is None or appearance is None:
            if (
                shape is not None
                or appearance is not None
                or reason != "invalid_or_missing_region"
                or self.v20_status != "unavailable"
                or self.v20_partial
            ):
                raise ValueError(
                    "invalid pairs require absent scores and unavailable status"
                )
            return
        if appearance < APPEARANCE_CONFLICT:
            expected = "appearance_conflict"
        elif not self.v20_partial and shape < COMPLETE_SHAPE_CONFLICT:
            expected = "shape_conflict"
        elif reason == "weak_foreground_evidence":
            expected = reason
        elif appearance >= MIN_APPEARANCE_SUPPORT and shape >= self.shape_threshold:
            expected = "compatible_foreground"
        else:
            expected = "inconclusive_pair"
        statuses = {
            "appearance_conflict": "inconsistent",
            "shape_conflict": "inconsistent",
            "compatible_foreground": "consistent",
            "weak_foreground_evidence": "unavailable",
            "inconclusive_pair": "unavailable",
        }
        if reason != expected or self.v20_status != statuses[expected]:
            raise ValueError(
                "V20 pair reason and status disagree with evidence thresholds"
            )

    @property
    def shape_threshold(self) -> float:
        return MIN_PARTIAL_SHAPE if self.v20_partial else MIN_COMPLETE_SHAPE


class PairCost(V1):
    version: Annotated[int, Field(ge=1, le=1)] = 1
    query_id: Id
    pairs: Annotated[int, Field(ge=1, le=4)]
    v19_charged_ms: NonNegative
    v20_charged_ms: NonNegative


def _validate_stages(methods: dict[str, PartialMaskDecision]) -> None:
    _validate_pair(methods["v19_local"], methods["v19_selective"])
    old, new = methods["v19_local"], methods["v20_local"]
    before = {region.candidate_id: region for region in old.regions}
    after = {region.candidate_id: region for region in new.regions}
    if before.keys() != after.keys():
        raise ValueError("V19 and V20 must process the same detector regions")
    if any(
        region.native_min_side is not None
        and region.native_min_side != after[cid].native_min_side
        for cid, region in before.items()
    ):
        raise ValueError("known native ROI side must agree across V19 and V20")
    if _by_region(methods["v20_selective"]) != after:
        raise ValueError(
            "V20 local and selective variants must share the same mask trace"
        )
    if not before and len({decision.status for decision in methods.values()}) != 1:
        raise ValueError("all methods must agree on an early detector stop")
    for candidate_id, previous in before.items():
        _validate_recovery(
            previous,
            after[candidate_id],
            previous_stage="V19",
            stage="V20",
            attempt="a partial attempt",
        )
    if "oracle" in methods:
        oracle = _by_region(methods["oracle"])
        if before.keys() != oracle.keys() or any(
            region.truth_available != oracle[cid].truth_available
            for cid, region in before.items()
        ):
            raise ValueError("generator truth must cover the same declared mask cohort")
    if all(
        region.mask_digest == after[cid].mask_digest for cid, region in before.items()
    ) and ((old.status, old.candidate_id) != (new.status, new.candidate_id)):
        raise ValueError("unchanged masks must preserve local selection")


def _pair_truth(
    row: _StudyRow[PartialMaskDecision], candidate_id: str
) -> PairTruth | None:
    label = row.label
    if row.query.data_kind == "physical" or label is None:
        return None
    if label.truth == "absent":
        return "different"
    if label.truth == "present" and label.target_candidate_id is not None:
        return "same" if candidate_id == label.target_candidate_id else "different"
    return "ambiguous"


def _validate_recovery_scores(
    row: _StudyRow[PartialMaskDecision], pairs: list[PartialEvidencePair]
) -> None:
    regions = _by_region(row.decisions["v20_local"])
    if not regions:
        return
    reference_scores = {pair.reference_partial_stability for pair in pairs}
    if len(reference_scores) != 1:
        raise ValueError("reference partial stability differs between candidate pairs")
    scores: dict[str | None, float | None] = {
        None: reference_scores.pop(),
        **{pair.candidate_id: pair.candidate_partial_stability for pair in pairs},
    }
    for candidate_id, region in regions.items():
        score = scores[candidate_id]
        if score is not None and not region.fallback_attempted:
            raise ValueError("partial stability requires an accounted partial attempt")
        if region.recovered and (score is None or score < MIN_PARTIAL_STABILITY):
            raise ValueError("partial recovery requires stable perturbation agreement")


def _validate_pair_evidence(
    row: _StudyRow[PartialMaskDecision], pair: PartialEvidencePair
) -> None:
    if pair.truth != _pair_truth(row, pair.candidate_id):
        raise ValueError("pair truth must agree with the independent identity label")
    before = _by_region(row.decisions["v19_local"])
    after = _by_region(row.decisions["v20_local"])
    ids = (None, pair.candidate_id)
    for regions, score in ((before, pair.v19_score), (after, pair.v20_shape_score)):
        if score is not None and any(regions[cid].status != "estimated" for cid in ids):
            raise ValueError("measured pair evidence requires a mask in both views")
    if (
        pair.v19_score is not None
        and before[None].mask_digest == before[pair.candidate_id].mask_digest
        and pair.v19_score < 1.0
    ):
        raise ValueError("identical comparable V19 masks must agree exactly")


def _validate_raw_context(
    local: PartialMaskDecision, pairs: list[PartialEvidencePair]
) -> str | None:
    local_ids = {pair.candidate_id for pair in pairs if pair.local_supported}
    expected = {local.candidate_id} if local.candidate_id is not None else set()
    if local_ids != expected:
        raise ValueError("pair support must reproduce the raw local decision")
    context_ids = {pair.candidate_id for pair in pairs if pair.context_supported}
    if not context_ids <= local_ids:
        raise ValueError(
            "raw context cannot promote or change the unique local proposal"
        )
    return next(iter(context_ids), None)


def _validate_selection(
    row: _StudyRow[PartialMaskDecision], pairs: list[PartialEvidencePair]
) -> None:
    local = row.decisions["v20_local"]
    before = row.decisions["v19_selective"]
    final = row.decisions["v20_selective"]
    context_id = _validate_raw_context(local, pairs)
    retained = before.candidate_id
    for pair in pairs:
        if pair.baseline_preserved != (retained == pair.candidate_id):
            raise ValueError(
                "preservation receipt must match the prior accepted V19 ID"
            )
        veto = (
            retained is None
            and pair.context_supported
            and pair.v20_status != "consistent"
        )
        if pair.veto_applied != veto:
            raise ValueError(
                "evidence veto disagrees with the frozen policy for new IDs"
            )
    accepted = next(
        (
            pair.candidate_id
            for pair in pairs
            if pair.context_supported and not pair.veto_applied
        ),
        None,
    )
    if final.candidate_id != (retained or accepted):
        raise ValueError(
            "selective must retain prior ID or reproduce gated full-context support"
        )
    if final.context_evaluated != (
        retained is not None or local.candidate_id is not None
    ):
        raise ValueError(
            "selective context receipt disagrees with unique local/prior support"
        )
    if (
        any(pair.veto_applied for pair in pairs)
        and final.status != "insufficient_evidence"
    ):
        raise ValueError("evidence veto must result in insufficient evidence")
    if (
        context_id is None
        and not final.context_evaluated
        and final.status != local.status
    ):
        raise ValueError("skipped context cannot change raw local status")


def _index_pairs(
    rows: list[_StudyRow[PartialMaskDecision]],
    pairs: list[PartialEvidencePair],
    costs: list[PairCost],
) -> dict[str, tuple[list[PartialEvidencePair], PairCost | None]]:
    query_ids = {row.query.query_id for row in rows}
    found: dict[str, list[PartialEvidencePair]] = defaultdict(list)
    for pair in pairs:
        if pair.query_id not in query_ids:
            raise ValueError("pair outside manifest")
        found[pair.query_id].append(pair)
    cost_index = {cost.query_id: cost for cost in costs}
    if len(cost_index) != len(costs) or cost_index.keys() - query_ids:
        raise ValueError("duplicate or out-of-manifest pair cost")
    result = {}
    for row in rows:
        cohort = found[row.query.query_id]
        expected = set(_by_region(row.decisions["v20_local"])) - {None}
        ids = {pair.candidate_id for pair in cohort}
        if ids != expected or len(ids) != len(cohort):
            raise ValueError("pairs must uniquely cover the processed detector cohort")
        cost = cost_index.get(row.query.query_id)
        _validate_cost(row, cohort, cost)
        _validate_recovery_scores(row, cohort)
        for pair in cohort:
            _validate_pair_evidence(row, pair)
        _validate_selection(row, cohort)
        result[row.query.query_id] = (cohort, cost)
    return result


def _validate_cost(
    row: _StudyRow[PartialMaskDecision],
    pairs: list[PartialEvidencePair],
    cost: PairCost | None,
) -> None:
    if not pairs and cost is None:
        return
    if cost is None or cost.pairs != len(pairs):
        raise ValueError("pair costs must cover all and only processed pairs")
    for method, time in (
        ("v19_selective", cost.v19_charged_ms),
        ("v20_selective", cost.v20_charged_ms),
    ):
        if time > row.decisions[method].elapsed_ms:
            raise ValueError("charged pair cost exceeds end-to-end selective time")


def _pair_status(pair: PartialEvidencePair, method: str) -> PairStatus:
    return pair.v19_status if method == "v19" else pair.v20_status


def _pair_counts(pairs: list[PartialEvidencePair], method: str) -> dict[str, object]:
    counts = Counter(_pair_status(pair, method) for pair in pairs)
    comparable = len(pairs) - counts["unavailable"]
    shape_scores = [
        score
        for pair in pairs
        if (score := pair.v19_score if method == "v19" else pair.v20_shape_score)
        is not None
    ]
    appearances = [
        pair.v20_appearance_score
        for pair in pairs
        if pair.v20_appearance_score is not None
    ]
    return {
        "pairs": len(pairs),
        "status_counts": {status: counts[status] for status in PAIR_STATUSES},
        "comparable_pairs": comparable,
        "availability_rate": _rate(comparable, len(pairs)),
        "consistency_rate_comparable": _rate(counts["consistent"], comparable),
        "consistency_rate_all": _rate(counts["consistent"], len(pairs)),
        "measured_shape_scores": len(shape_scores),
        "shape_score": _elapsed_summary(shape_scores),
        "mean_shape_score": mean(shape_scores) if shape_scores else None,
        "appearance_score": _elapsed_summary(appearances) if method == "v20" else None,
    }


def _pair_method(pairs: list[PartialEvidencePair], method: str) -> dict[str, object]:
    same = [pair for pair in pairs if pair.truth == "same"]
    different = [pair for pair in pairs if pair.truth == "different"]
    same_report = _pair_counts(same, method)
    different_report = _pair_counts(different, method)
    known = [(pair.truth, _pair_status(pair, method)) for pair in same + different]
    correct = sum(
        (truth, status) in {("same", "consistent"), ("different", "inconsistent")}
        for truth, status in known
    )
    comparable = sum(status != "unavailable" for _, status in known)
    return {
        **_pair_counts(pairs, method),
        "same": same_report,
        "different": different_report,
        "ambiguous_truth_pairs": sum(pair.truth == "ambiguous" for pair in pairs),
        "unlabelled_pairs": sum(pair.truth is None for pair in pairs),
        "labelled_comparable_pairs": comparable,
        "evidence_classification_accuracy_comparable": _rate(correct, comparable),
        "false_consistency_rate_different_comparable": different_report[
            "consistency_rate_comparable"
        ],
        "false_consistency_rate_different_all": different_report[
            "consistency_rate_all"
        ],
    }


def _paired_changes(pairs: list[PartialEvidencePair]) -> dict[str, object]:
    return {
        "pairs": len(pairs),
        "newly_comparable": sum(
            pair.v19_status == "unavailable" and pair.v20_status != "unavailable"
            for pair in pairs
        ),
        "lost_comparability": sum(
            pair.v19_status != "unavailable" and pair.v20_status == "unavailable"
            for pair in pairs
        ),
        "newly_consistent": sum(
            pair.v19_status != "consistent" and pair.v20_status == "consistent"
            for pair in pairs
        ),
        "lost_consistency": sum(
            pair.v19_status == "consistent" and pair.v20_status != "consistent"
            for pair in pairs
        ),
    }


def _gate_summary(
    rows: list[_StudyRow[PartialMaskDecision]], pairs: list[PartialEvidencePair]
) -> dict[str, object]:
    vetoed = [pair for pair in pairs if pair.veto_applied]
    known = any(pair.truth in {"same", "different"} for pair in pairs)
    retained = [pair for pair in pairs if pair.baseline_preserved]
    return {
        "raw_local_accepted": sum(pair.local_supported for pair in pairs),
        "raw_context_accepted": sum(pair.context_supported for pair in pairs),
        "prior_ids_preserved": len(retained),
        "prior_ids_with_raw_context_disagreement": sum(
            not pair.context_supported for pair in retained
        ),
        "prior_ids_with_evidence_disagreement": sum(
            pair.v20_status != "consistent" for pair in retained
        ),
        "new_ids_accepted": sum(
            row.decisions["v19_selective"].candidate_id is None
            and row.decisions["v20_selective"].candidate_id is not None
            for row in rows
        ),
        "new_ids_vetoed": len(vetoed),
        "correct_context_candidates_vetoed": sum(
            pair.truth == "same" for pair in vetoed
        )
        if known
        else None,
        "different_context_candidates_vetoed": sum(
            pair.truth == "different" for pair in vetoed
        )
        if known
        else None,
        "ambiguous_or_unlabelled_candidates_vetoed": sum(
            pair.truth in {None, "ambiguous"} for pair in vetoed
        ),
    }


def _cross_view_report(
    rows: list[_StudyRow[PartialMaskDecision]],
    pairs: list[PartialEvidencePair],
) -> dict[str, object]:
    partial = [pair for pair in pairs if pair.v20_partial]
    return {
        "v19": _pair_method(pairs, "v19"),
        "v20": _pair_method(pairs, "v20"),
        "paired_all": _paired_changes(pairs),
        "paired_same": _paired_changes(
            [pair for pair in pairs if pair.truth == "same"]
        ),
        "paired_different": _paired_changes(
            [pair for pair in pairs if pair.truth == "different"]
        ),
        "observed_border_touch_partial": {
            "v19": _pair_method(partial, "v19"),
            "v20": _pair_method(partial, "v20"),
        },
        "v20_reason_counts": dict(Counter(pair.v20_reason for pair in pairs)),
        "selective_gate": _gate_summary(rows, pairs),
    }


def _size_bucket(side: int | None) -> str:
    if side is None:
        return "unknown"
    if side < MIN_NATIVE_SIDE:
        return "below_24"
    if side < SMALL_NATIVE_LIMIT:
        return "24_to_47"
    return "at_least_48"


def _native_recovery(rows: list[_StudyRow[PartialMaskDecision]]) -> dict[str, object]:
    cohorts: dict[str, list[PartialMaskRegion]] = defaultdict(list)
    for row in rows:
        previous = _by_region(row.decisions["v19_local"])
        for region in row.decisions["v20_local"].regions:
            if previous[region.candidate_id].status == "unavailable":
                cohorts[_size_bucket(region.native_min_side)].append(region)
    summary: dict[str, object] = {}
    for size in ("unknown", "below_24", "24_to_47", "at_least_48"):
        regions = cohorts[size]
        recovered = [region for region in regions if region.recovered]
        eligible = sum(region.truth_available for region in regions)
        measured = sum(region.iou is not None for region in recovered)
        qualified = sum(region.qualifying for region in recovered)
        summary[size] = {
            "previously_unavailable_regions": len(regions),
            "truth_bearing_previously_unavailable_regions": eligible,
            "partial_attempts": sum(region.fallback_attempted for region in regions),
            "newly_accepted_masks": len(recovered),
            "newly_accepted_truth_bearing_masks": measured,
            "qualifying_recoveries": qualified if eligible else None,
            "qualifying_recovery_rate": _rate(qualified, eligible),
            "newly_accepted_mask_precision": _rate(qualified, measured),
        }
    return summary


def _recovery_stability(pairs: list[PartialEvidencePair]) -> dict[str, object]:
    unique = {
        (pair.query_id, cid): score
        for pair in pairs
        for cid, score in (
            (None, pair.reference_partial_stability),
            (pair.candidate_id, pair.candidate_partial_stability),
        )
        if score is not None
    }
    return {
        "minimum_partial_stability": MIN_PARTIAL_STABILITY,
        "measured_regions": len(unique),
        "score": _elapsed_summary(list(unique.values())),
    }


def _summary(
    rows: list[_StudyRow[PartialMaskDecision]],
    pairs: list[PartialEvidencePair],
    costs: list[PairCost],
) -> dict[str, object]:
    methods = {}
    for method in METHODS:
        cohort = [row for row in rows if method in row.decisions]
        if cohort:
            baseline = "v19_local" if method in LOCAL_METHODS else "v19_selective"
            methods[method] = {
                "baseline_method": baseline,
                **_method_summary(cohort, method, baseline_method=baseline),
                "mask_quality": _mask_quality(
                    [row.decisions[method] for row in cohort]
                ),
            }
    return {
        "queries": len(rows),
        "physical_identity_truth_available": any(row.physical_truth for row in rows),
        "qualifying_iou_threshold": MIN_QUALIFYING_IOU,
        "methods": methods,
        "partial_recovery": _recovery_summary(
            rows, baseline="v19_local", method="v20_local", stage="partial"
        ),
        "native_roi_recovery": _native_recovery(rows),
        "partial_stability": _recovery_stability(pairs),
        "cross_view_evidence": _cross_view_report(rows, pairs),
        "pair_comparison_cost": {
            "processed_queries": len(costs),
            "pairs": sum(cost.pairs for cost in costs),
            "v19_charged_ms": _elapsed_summary([cost.v19_charged_ms for cost in costs]),
            "v20_charged_ms": _elapsed_summary([cost.v20_charged_ms for cost in costs]),
        },
        "paired_local_identity_comparison": _identity_comparison(
            rows, "v19_local", "v20_local"
        ),
        "paired_selective_identity_comparison": _identity_comparison(
            rows, "v19_selective", "v20_selective"
        ),
        "v19_context_comparison": _veto_summary(rows, "v19_local", "v19_selective"),
    }


def evaluate_partial_evidence_study(
    queries: list[ForegroundQuery],
    decisions: list[PartialMaskDecision],
    pairs: list[PartialEvidencePair],
    costs: list[PairCost],
    labels: list[ROILabel] | None = None,
) -> dict[str, object]:
    """Evaluate equal detector cohorts, mask lineage and the frozen prior-ID gate."""
    rows = _index_study_rows(
        queries,
        decisions,
        labels,
        methods_in_study=METHODS,
        primary=PRIMARY,
        validate_stages=_validate_stages,
        baseline_method="v19_local",
    )
    indexed = _index_pairs(rows, pairs, costs)

    def summarize(group: list[_StudyRow[PartialMaskDecision]]) -> dict[str, object]:
        group_pairs = [pair for row in group for pair in indexed[row.query.query_id][0]]
        group_costs = [
            cost
            for row in group
            if (cost := indexed[row.query.query_id][1]) is not None
        ]
        return _summary(group, group_pairs, group_costs)

    return _group_report(rows, METHODS, summarize)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, help="Additional trusted evidence directory"
    )
    parser.add_argument("--queries", type=Path, required=True)
    parser.add_argument("--decisions", type=Path, required=True)
    parser.add_argument("--stability-pairs", type=Path, required=True)
    parser.add_argument("--stability-costs", type=Path, required=True)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--output", type=Path, help="Create a new report file")
    args = parser.parse_args(argv)
    try:
        report = evaluate_partial_evidence_study(
            _load(args.queries, ForegroundQuery, args.root),
            _load(args.decisions, PartialMaskDecision, args.root),
            _load(args.stability_pairs, PartialEvidencePair, args.root),
            _load(args.stability_costs, PairCost, args.root),
            _load(args.labels, ROILabel, args.root) if args.labels else None,
        )
        rendered = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    except (OSError, ValueError):
        print("Invalid partial evidence study inputs.", file=sys.stderr)
        return 2
    if args.output:
        try:
            write_new_report(args.output, rendered, args.root)
        except (OSError, ValueError):
            print("Cannot write partial evidence study report.", file=sys.stderr)
            return 2
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
