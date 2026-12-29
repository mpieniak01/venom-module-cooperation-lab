"""Independent offline V21 spatial-detail evidence evaluation on V20 inputs."""

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass
from math import isclose, isfinite
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from ..language.research_cli import write_new_report
from . import V1, Id, NonNegative
from .adaptive_mask_study import (
    Fraction,
    _by_region,
    _identity_comparison,
    _RecoveryDecision,
)
from .contour_mask_study import PAIR_STATUSES, PairStatus, PairTruth
from .contrastive_study import _method_summary
from .foreground_roi import ForegroundQuery
from .identity import EvidenceStatus, _elapsed_summary, _load, _rate
from .mask_study import _group_report, _index_study_rows, _StudyRow
from .paired_roi import ROILabel, _outcome
from .partial_evidence_study import (
    METHODS as BASELINE_METHODS,
)
from .partial_evidence_study import (
    PRIMARY as BASELINE_PRIMARY,
)
from .partial_evidence_study import (
    PairCost,
    PartialEvidencePair,
    PartialMaskDecision,
    PartialMaskRegion,
    _index_pairs,
    _pair_truth,
    _validate_stages,
)
from .partial_evidence_study import (
    PairReason as BaselinePairReason,
)

Method = Literal["v20_selective", "v21_selective"]
METHODS: tuple[Method, ...] = ("v20_selective", "v21_selective")
PairReason = Literal[
    "invalid_or_missing_region",
    "weak_spatial_evidence",
    "insufficient_spatial_overlap",
    "spatial_appearance_conflict",
    "compatible_spatial_foreground",
    "inconclusive_spatial_pair",
    "ambiguous_spatial_alignment",
]

# Independent copy of the frozen Vision contract. Keep these values in
# lockstep with the pre-TEST release receipt, rather than importing Vision.
MIN_SPATIAL_OVERLAP = 0.55
MIN_PARTIAL_OVERLAP = 0.45
MIN_SPATIAL_SUPPORT = 0.76
SPATIAL_CONFLICT = 0.57

FRESH_MODES = ("perspective", "photometric", "combined", "twins")
SIMILAR_CASES = (
    "similar_competitor",
    "shared_background_different",
    "swapped_pattern_different",
    "shared_detail_different",
)
FixtureStratum = Literal["perspective", "photometric", "combined", "twins"]
FixtureCase = Literal[
    "perspective_same",
    "relit_same",
    "similar_competitor",
    "shared_background_different",
    "swapped_pattern_different",
    "shared_detail_different",
    "identical_twins",
    "empty",
]
NativeSide = Annotated[int, Field(ge=24)]


class FixturePairCondition(V1):
    """Independent generation metadata, including candidate pairs never processed."""

    query_id: Id
    candidate_id: Id
    stratum: FixtureStratum
    case: FixtureCase
    similar_different: bool
    identical_twin: bool
    perspective_change: bool
    photometric_change: bool
    reference_native_min_side: NativeSide
    candidate_native_min_side: NativeSide
    reference_partial: bool
    candidate_partial: bool

    @property
    def small_roi(self) -> bool:
        return min(self.reference_native_min_side, self.candidate_native_min_side) < 48

    @property
    def partial(self) -> bool:
        return self.reference_partial or self.candidate_partial


class SpatialEvidenceDecision(_RecoveryDecision):
    method: Literal["v21_selective"]
    local_methods = set()
    context_methods = {"v21_selective"}
    regions: Annotated[tuple[PartialMaskRegion, ...], Field(max_length=5)]


class _SpatialComparison(V1):
    query_id: Id
    candidate_id: Id
    truth: PairTruth | None
    v21_status: PairStatus
    v21_shape_score: Fraction | None
    v21_appearance_score: Fraction | None
    v21_partial: bool
    v21_reason: PairReason
    v21_elapsed_ms: NonNegative

    @model_validator(mode="after")
    def check_scores(self) -> Self:
        shape, appearance = self.v21_shape_score, self.v21_appearance_score
        reason = self.v21_reason
        overlap = MIN_PARTIAL_OVERLAP if self.v21_partial else MIN_SPATIAL_OVERLAP
        if shape is None:
            if (
                appearance is not None
                or reason not in {"weak_spatial_evidence", "invalid_or_missing_region"}
                or (reason == "invalid_or_missing_region" and self.v21_partial)
            ):
                raise ValueError("unscored spatial evidence has an invalid reason")
            expected = "unavailable"
        elif shape < overlap:
            if appearance is not None or reason != "insufficient_spatial_overlap":
                raise ValueError("insufficient overlap cannot carry a spatial match")
            expected = "unavailable"
        else:
            expected = self._scored_status(appearance)
        if self.v21_status != expected:
            raise ValueError("spatial status disagrees with frozen thresholds")
        return self

    def _scored_status(self, appearance: float | None) -> PairStatus:
        expected: PairStatus
        if appearance is None:
            raise ValueError("comparable overlap requires a spatial score")
        if not self.v21_partial and appearance <= SPATIAL_CONFLICT:
            expected_reason, expected = "spatial_appearance_conflict", "inconsistent"
        elif appearance >= MIN_SPATIAL_SUPPORT:
            if self.v21_reason == "ambiguous_spatial_alignment":
                return "unavailable"
            expected_reason, expected = "compatible_spatial_foreground", "consistent"
        else:
            expected_reason, expected = "inconclusive_spatial_pair", "unavailable"
        if self.v21_reason != expected_reason:
            raise ValueError("spatial reason disagrees with frozen thresholds")
        return expected


class SpatialEvidencePair(_SpatialComparison):
    baseline_preserved: bool
    veto_applied: bool


class OracleSpatialPair(_SpatialComparison):
    """Diagnostic only: spatial comparison using independent oracle masks."""

    v20_status: PairStatus
    v20_shape_score: Fraction | None
    v20_appearance_score: Fraction | None
    v20_partial: bool
    v20_reason: BaselinePairReason
    v20_elapsed_ms: NonNegative

    def baseline(self) -> PartialEvidencePair:
        return PartialEvidencePair(
            version=self.version,
            query_id=self.query_id,
            candidate_id=self.candidate_id,
            truth=self.truth,
            v19_status="unavailable",
            v19_score=None,
            v20_status=self.v20_status,
            v20_shape_score=self.v20_shape_score,
            v20_appearance_score=self.v20_appearance_score,
            v20_partial=self.v20_partial,
            v20_reason=self.v20_reason,
            reference_partial_stability=None,
            candidate_partial_stability=None,
            local_supported=False,
            context_supported=False,
            baseline_preserved=False,
            veto_applied=False,
        )

    def spatial(self) -> SpatialEvidencePair:
        return SpatialEvidencePair(
            **self.model_dump(include=set(_SpatialComparison.model_fields)),
            baseline_preserved=False,
            veto_applied=False,
        )

    @model_validator(mode="after")
    def check_baseline_scores(self) -> Self:
        self.baseline()
        return self


@dataclass(frozen=True)
class _MatchedPair:
    truth: PairTruth | None
    condition: FixturePairCondition | None
    baseline: PartialEvidencePair | None
    spatial: SpatialEvidencePair | None

    @property
    def similar_different(self) -> bool:
        return self.condition is not None and self.condition.similar_different

    def status(self, method: Method) -> PairStatus:
        if method == "v20_selective":
            return self.baseline.v20_status if self.baseline else "unavailable"
        return self.spatial.v21_status if self.spatial else "unavailable"


def _fresh_query(query: ForegroundQuery) -> bool:
    return query.query_id.startswith(("v21_", "dev-"))


def _validate_condition(
    row: _StudyRow[PartialMaskDecision], condition: FixturePairCondition
) -> None:
    if row.query.control_stratum != f"{condition.stratum}_{condition.case}":
        raise ValueError("fixture condition disagrees with manifest stratum")
    truth = _pair_truth(row, condition.candidate_id)
    if condition.similar_different != (
        condition.case in SIMILAR_CASES and truth == "different"
    ):
        raise ValueError("similar-different control disagrees with independent truth")
    if condition.identical_twin != (
        condition.case == "identical_twins" and truth == "ambiguous"
    ):
        raise ValueError("identical-twin control disagrees with independent truth")
    expected = {
        "perspective_same": {"same"},
        "relit_same": {"same"},
        "similar_competitor": {"same", "different"},
        "shared_background_different": {"different"},
        "swapped_pattern_different": {"different"},
        "shared_detail_different": {"different"},
        "identical_twins": {"ambiguous"},
        "empty": set(),
    }
    if truth is None or truth not in expected[condition.case]:
        raise ValueError("fixture case requires matching independent truth")
    _validate_variation(condition)

    # Native geometry is supplied by the generator; if measured in the trace,
    # its minimum side must agree with the independent native ROI.
    regions = {
        item.candidate_id: item for item in row.decisions["v20_selective"].regions
    }
    for cid, native_side in (
        (None, condition.reference_native_min_side),
        (condition.candidate_id, condition.candidate_native_min_side),
    ):
        if cid in regions and regions[cid].native_min_side not in {None, native_side}:
            raise ValueError("fixture native ROI differs from measured region")


def _validate_variation(condition: FixturePairCondition) -> None:
    perspective = (
        condition.case != "shared_background_different"
        and condition.stratum != "photometric"
    )
    photometric = condition.case != "shared_background_different" and (
        condition.stratum in {"photometric", "combined"}
        or condition.case == "relit_same"
        or (
            condition.stratum == "twins"
            and condition.case in {"identical_twins", "shared_detail_different"}
        )
    )
    if (condition.perspective_change, condition.photometric_change) != (
        perspective,
        photometric,
    ):
        raise ValueError("fixture variation flags disagree with declared control")


def _index_conditions(
    rows: list[_StudyRow[PartialMaskDecision]],
    conditions: list[FixturePairCondition],
) -> dict[tuple[str, str], FixturePairCondition]:
    index = {(item.query_id, item.candidate_id): item for item in conditions}
    expected = {
        (row.query.query_id, candidate.candidate_id)
        for row in rows
        if _fresh_query(row.query)
        for candidate in row.query.candidates
    }
    if len(index) != len(conditions) or index.keys() != expected:
        raise ValueError(
            "fixture metadata must uniquely cover all fresh manifest pairs"
        )
    for row in rows:
        if not _fresh_query(row.query):
            continue
        if row.query.data_kind != "synthetic" or row.label is None:
            raise ValueError("fresh fixture requires an independent synthetic label")
        query_conditions = [
            index[row.query.query_id, candidate.candidate_id]
            for candidate in row.query.candidates
        ]
        references = {
            (condition.reference_partial, condition.reference_native_min_side)
            for condition in query_conditions
        }
        if len(references) > 1:
            raise ValueError("fixture pairs disagree on common reference metadata")
        for condition in query_conditions:
            _validate_condition(row, condition)
    return index


def _validate_pair(
    before: PartialMaskDecision, pair: PartialEvidencePair, spatial: SpatialEvidencePair
) -> None:
    if pair.truth != spatial.truth:
        raise ValueError("spatial pair truth differs from validated baseline")
    regions = _by_region(before)
    has_masks = all(
        regions[cid].status == "estimated" for cid in (None, pair.candidate_id)
    )
    if not has_masks and spatial.v21_reason != "invalid_or_missing_region":
        raise ValueError("spatial evidence requires estimated V20 masks in both views")
    retained = before.candidate_id
    if spatial.baseline_preserved != (retained == spatial.candidate_id):
        raise ValueError("retention receipt differs from V20 accepted ID")
    expected_veto = (
        retained is None
        and pair.local_supported
        and pair.context_supported
        and spatial.v21_status != "consistent"
    )
    if spatial.veto_applied != expected_veto:
        raise ValueError("spatial veto differs from frozen new-ID policy")


def _validate_decision(
    row: _StudyRow[PartialMaskDecision],
    new: SpatialEvidenceDecision,
    pairs: list[_MatchedPair],
) -> None:
    previous = row.decisions["v20_selective"]
    new.validate_query(row.query)
    # The entire V20 trace, including attempt IDs, masks, IoU, native sizes,
    # and context receipt, is frozen. V21 changes only the final gate and cost.
    changed = {"method", "candidate_id", "status", "elapsed_ms"}
    if previous.model_dump(exclude=changed) != new.model_dump(exclude=changed):
        raise ValueError("V21 altered the V20 region or context trace")
    newly_supported = next(
        (
            pair.spatial.candidate_id
            for pair in pairs
            if pair.baseline is not None
            and pair.spatial is not None
            and pair.baseline.local_supported
            and pair.baseline.context_supported
            and pair.spatial.v21_status == "consistent"
        ),
        None,
    )
    selected = previous.candidate_id or newly_supported
    status: EvidenceStatus = "supported" if selected else previous.status
    if (new.candidate_id, new.status) != (selected, status):
        raise ValueError("V21 selection must preserve prior ID or match gated context")
    times = [pair.spatial.v21_elapsed_ms for pair in pairs if pair.spatial is not None]
    charged = previous.elapsed_ms + sum(times)
    if new.elapsed_ms < previous.elapsed_ms or (
        new.elapsed_ms != charged
        and (
            not times
            or not isclose(new.elapsed_ms, charged, rel_tol=1e-9, abs_tol=1e-9)
        )
    ):
        raise ValueError(
            "V21 cost must equal V20 decision plus all spatial comparisons"
        )


def _match_query_pairs(
    row: _StudyRow[PartialMaskDecision],
    baseline_pairs: list[PartialEvidencePair],
    spatial: dict[tuple[str, str], SpatialEvidencePair],
    conditions: dict[tuple[str, str], FixturePairCondition],
) -> list[_MatchedPair]:
    query_id = row.query.query_id
    before = row.decisions["v20_selective"]
    matched = []
    for pair in baseline_pairs:
        after = spatial[query_id, pair.candidate_id]
        _validate_pair(before, pair, after)
        matched.append(
            _MatchedPair(
                pair.truth,
                conditions.get((query_id, pair.candidate_id)),
                pair,
                after,
            )
        )
    # No comparison receipt for early-stopped candidates; these still
    # belong in the fresh labelled coverage denominator.
    if _fresh_query(row.query):
        for candidate in row.query.candidates:
            key = (query_id, candidate.candidate_id)
            if key not in spatial:
                matched.append(
                    _MatchedPair(
                        _pair_truth(row, candidate.candidate_id),
                        conditions[key],
                        None,
                        None,
                    )
                )
    return matched


def _index_spatial(
    rows: list[_StudyRow[PartialMaskDecision]],
    old: dict[str, tuple[list[PartialEvidencePair], PairCost | None]],
    decisions: list[SpatialEvidenceDecision],
    pairs: list[SpatialEvidencePair],
    conditions: dict[tuple[str, str], FixturePairCondition],
) -> tuple[list[_StudyRow[_RecoveryDecision]], dict[str, list[_MatchedPair]]]:
    index = {item.query_id: item for item in decisions}
    if len(index) != len(decisions) or index.keys() != old.keys():
        raise ValueError("duplicate or missing spatial decision for baseline cohort")
    spatial = {(item.query_id, item.candidate_id): item for item in pairs}
    expected = {
        (pair.query_id, pair.candidate_id)
        for group, _ in old.values()
        for pair in group
    }
    if len(spatial) != len(pairs) or spatial.keys() != expected:
        raise ValueError("spatial comparisons must uniquely cover V20 pairs")
    joined = {}
    combined: list[_StudyRow[_RecoveryDecision]] = []
    for row in rows:
        query_id = row.query.query_id
        before = row.decisions["v20_selective"]
        matched = _match_query_pairs(row, old[query_id][0], spatial, conditions)
        after_decision = index[query_id]
        _validate_decision(row, after_decision, matched)
        joined[query_id] = matched
        combined.append(
            _StudyRow(
                row.query,
                {"v20_selective": before, "v21_selective": after_decision},
                row.label,
            )
        )
    return combined, joined


def _oracle_comparison(
    row: _StudyRow[PartialMaskDecision],
    pair: _MatchedPair,
    index: dict[tuple[str, str], OracleSpatialPair],
) -> _MatchedPair:
    if pair.baseline is None:
        return pair
    item = index[row.query.query_id, pair.baseline.candidate_id]
    if item.truth != pair.truth:
        raise ValueError("oracle truth disagrees with independent fixture label")
    regions = _by_region(row.decisions["oracle"])
    has_masks = all(
        regions[cid].status == "estimated" for cid in (None, item.candidate_id)
    )
    if not has_masks and (
        item.v20_reason != "invalid_or_missing_region"
        or item.v21_reason != "invalid_or_missing_region"
    ):
        raise ValueError("oracle spatial evidence requires both oracle masks")
    return _MatchedPair(item.truth, pair.condition, item.baseline(), item.spatial())


def _index_oracle(
    rows: list[_StudyRow[PartialMaskDecision]],
    paired: dict[str, list[_MatchedPair]],
    oracle: list[OracleSpatialPair],
) -> dict[str, list[_MatchedPair]]:
    expected = {
        (pair.baseline.query_id, pair.baseline.candidate_id)
        for group in paired.values()
        for pair in group
        if pair.baseline is not None and pair.condition is not None
    }
    index = {(item.query_id, item.candidate_id): item for item in oracle}
    if len(index) != len(oracle) or index.keys() != expected:
        raise ValueError("oracle must uniquely cover all processed fresh pairs")
    joined = {}
    for row in rows:
        cohort = []
        for pair in paired[row.query.query_id]:
            if pair.condition is not None:
                cohort.append(_oracle_comparison(row, pair, index))
        joined[row.query.query_id] = cohort
    return joined


def _counts(pairs: list[_MatchedPair], method: Method) -> dict[str, object]:
    counts = Counter(pair.status(method) for pair in pairs)
    comparable = len(pairs) - counts["unavailable"]
    return {
        "pairs": len(pairs),
        "processed_pairs": sum(pair.spatial is not None for pair in pairs),
        "status_counts": {status: counts[status] for status in PAIR_STATUSES},
        "comparable_pairs": comparable,
        "availability_rate": _rate(comparable, len(pairs)),
        "consistency_rate_comparable": _rate(counts["consistent"], comparable),
        "consistency_rate_all": _rate(counts["consistent"], len(pairs)),
    }


def _pair_summary(pairs: list[_MatchedPair], method: Method) -> dict[str, object]:
    groups = {
        "same": [pair for pair in pairs if pair.truth == "same"],
        "different": [pair for pair in pairs if pair.truth == "different"],
        "similar_different": [pair for pair in pairs if pair.similar_different],
        "ambiguous": [pair for pair in pairs if pair.truth == "ambiguous"],
        "unlabelled": [pair for pair in pairs if pair.truth is None],
    }
    report = {name: _counts(group, method) for name, group in groups.items()}
    return {
        **_counts(pairs, method),
        **report,
        "false_consistency_rate_different_comparable": report["different"][
            "consistency_rate_comparable"
        ],
        "false_consistency_rate_similar_different_comparable": report[
            "similar_different"
        ]["consistency_rate_comparable"],
    }


def _counts_change(pairs: list[_MatchedPair]) -> dict[str, object]:
    before = [pair.status("v20_selective") for pair in pairs]
    after = [pair.status("v21_selective") for pair in pairs]
    return {
        "pairs": len(pairs),
        "newly_comparable": sum(
            old == "unavailable" and new != "unavailable"
            for old, new in zip(before, after, strict=True)
        ),
        "lost_comparability": sum(
            old != "unavailable" and new == "unavailable"
            for old, new in zip(before, after, strict=True)
        ),
        "newly_consistent": sum(
            old != "consistent" and new == "consistent"
            for old, new in zip(before, after, strict=True)
        ),
        "lost_consistency": sum(
            old == "consistent" and new != "consistent"
            for old, new in zip(before, after, strict=True)
        ),
    }


def _compare_pairs(pairs: list[_MatchedPair]) -> dict[str, object]:
    return {
        "v20": _pair_summary(pairs, "v20_selective"),
        "v21": _pair_summary(pairs, "v21_selective"),
        "paired_all": _counts_change(pairs),
        "paired_same": _counts_change([pair for pair in pairs if pair.truth == "same"]),
        "paired_different": _counts_change(
            [pair for pair in pairs if pair.truth == "different"]
        ),
        "paired_similar_different": _counts_change(
            [pair for pair in pairs if pair.similar_different]
        ),
        "v21_reason_counts": dict(
            Counter(
                pair.spatial.v21_reason if pair.spatial is not None else "not_processed"
                for pair in pairs
            )
        ),
        "v21_shape_score": _elapsed_summary(
            [
                score
                for pair in pairs
                if pair.spatial is not None
                and (score := pair.spatial.v21_shape_score) is not None
            ]
        ),
        "v21_appearance_score": _elapsed_summary(
            [
                score
                for pair in pairs
                if pair.spatial is not None
                and (score := pair.spatial.v21_appearance_score) is not None
            ]
        ),
    }


def _selective_gate(
    rows: list[_StudyRow[_RecoveryDecision]], pairs: list[_MatchedPair]
) -> dict[str, object]:
    retained = [
        pair
        for pair in pairs
        if pair.spatial is not None and pair.spatial.baseline_preserved
    ]
    vetoed = [
        pair for pair in pairs if pair.spatial is not None and pair.spatial.veto_applied
    ]
    labelled = any(pair.truth is not None for pair in pairs)
    return {
        "raw_local_accepted": sum(
            pair.baseline.local_supported for pair in pairs if pair.baseline is not None
        ),
        "raw_context_accepted": sum(
            pair.baseline.context_supported
            for pair in pairs
            if pair.baseline is not None
        ),
        "prior_ids_preserved": len(retained),
        "prior_ids_with_spatial_disagreement": sum(
            pair.status("v21_selective") != "consistent" for pair in retained
        ),
        "new_ids_accepted": sum(
            row.decisions["v20_selective"].candidate_id is None
            and row.decisions["v21_selective"].candidate_id is not None
            for row in rows
        ),
        "new_ids_vetoed": len(vetoed),
        "correct_context_candidates_vetoed": sum(
            pair.truth == "same" for pair in vetoed
        )
        if labelled
        else None,
        "different_context_candidates_vetoed": sum(
            pair.truth == "different" for pair in vetoed
        )
        if labelled
        else None,
        "ambiguous_or_unlabelled_candidates_vetoed": sum(
            pair.truth in {None, "ambiguous"} for pair in vetoed
        ),
    }


def _cost_report(
    rows: list[_StudyRow[_RecoveryDecision]], pairs: list[_MatchedPair]
) -> dict[str, object]:
    baseline = _elapsed_summary(
        [row.decisions["v20_selective"].elapsed_ms for row in rows]
    )
    spatial = _elapsed_summary(
        [row.decisions["v21_selective"].elapsed_ms for row in rows]
    )
    before, after = baseline["p95"], spatial["p95"]
    ratio = (
        after / before
        if isinstance(before, float) and before > 0 and isinstance(after, float)
        else None
    )
    if ratio is not None and not isfinite(ratio):
        ratio = None
    processed = [pair.spatial for pair in pairs if pair.spatial is not None]
    return {
        "processed_queries": len({pair.query_id for pair in processed}),
        "pairs": len(processed),
        "v20_selective_elapsed_ms": baseline,
        "v21_selective_elapsed_ms": spatial,
        "pair_elapsed_ms": _elapsed_summary(
            [pair.v21_elapsed_ms for pair in processed]
        ),
        "additional_elapsed_ms_per_query": _elapsed_summary(
            [
                row.decisions["v21_selective"].elapsed_ms
                - row.decisions["v20_selective"].elapsed_ms
                for row in rows
            ]
        ),
        "p95_ratio": ratio,
        "p95_at_most_twice": (
            isinstance(before, float)
            and isinstance(after, float)
            and after <= 2 * before
        ),
        "all_pairs_and_costs_reconciled": True,
    }


def _mode_pairs(pairs: list[_MatchedPair], mode: str) -> list[_MatchedPair]:
    return [
        pair
        for pair in pairs
        if pair.condition is not None and pair.condition.stratum == mode
    ]


def _comparable(pairs: list[_MatchedPair], method: Method) -> int:
    return sum(pair.status(method) != "unavailable" for pair in pairs)


def _pair_protocol_checks(pairs: list[_MatchedPair]) -> dict[str, object]:
    # Only fresh designated-control strata enter H1/H2. Results from other
    # cohorts are still reported, but absent exposure cannot pass a gate.
    fresh = [pair for mode in FRESH_MODES for pair in _mode_pairs(pairs, mode)]
    same = [pair for pair in fresh if pair.truth == "same"]
    similar = [pair for pair in fresh if pair.similar_different]
    same_before = _comparable(same, "v20_selective")
    same_after = _comparable(same, "v21_selective")
    similar_comparable = _comparable(similar, "v21_selective")
    same_consistent = sum(pair.status("v21_selective") == "consistent" for pair in same)
    similar_false = sum(
        pair.status("v21_selective") == "consistent" for pair in similar
    )
    combined_same = [
        pair for pair in _mode_pairs(fresh, "combined") if pair.truth == "same"
    ]

    # Use integer inequalities so the frozen boundary is exact.
    same_consistency_ok = same_after > 0 and 5 * same_consistent >= 4 * same_after
    h1 = {
        "similar_different_comparable_at_least_20": similar_comparable >= 20,
        "similar_different_false_consistency_at_most_20pct": (
            similar_comparable > 0 and 5 * similar_false <= similar_comparable
        ),
        "same_comparable_at_least_20": same_after >= 20,
        "same_consistency_at_least_80pct": same_consistency_ok,
    }
    h2 = {
        "same_availability_gain_at_least_10pp": (
            bool(same) and 10 * (same_after - same_before) >= len(same)
        ),
        "same_consistency_at_least_80pct": same_consistency_ok,
        "combined_same_comparable_at_least_10": (
            _comparable(combined_same, "v21_selective") >= 10
        ),
    }
    return {
        "H1": {"passed": all(h1.values()), "checks": h1},
        "H2": {"passed": all(h2.values()), "checks": h2},
    }


def _identity_counts(
    labelled: list[_StudyRow[_RecoveryDecision]],
) -> tuple[int, int, int, int]:
    outcomes = [
        (
            _outcome(row.decisions["v20_selective"].as_baseline(), row.label),
            _outcome(row.decisions["v21_selective"].as_baseline(), row.label),
        )
        for row in labelled
        if row.label is not None
    ]
    positives = sum(
        row.label is not None and row.label.truth == "present" for row in labelled
    )
    gained = sum(old != "correct" and new == "correct" for old, new in outcomes)
    lost = sum(old == "correct" and new != "correct" for old, new in outcomes)
    false = {"wrong", "unjustified"}
    new_false = sum(old not in false and new in false for old, new in outcomes)
    return positives, gained, lost, new_false


def _identity_protocol_check(
    rows: list[_StudyRow[_RecoveryDecision]],
) -> dict[str, object]:
    labelled = [row for row in rows if row.label is not None]
    if not labelled:
        return {
            "passed": None,
            "checks": {
                "id_gain_at_least_5pp": None,
                "no_new_false_or_lost_correct": None,
                "prior_ids_and_gate_validated": True,
            },
            "positive_queries": None,
            "gained_correct": None,
            "lost_correct": None,
            "new_false": None,
            "correct_id_gain": None,
        }
    positives, gained, lost, new_false = _identity_counts(labelled)
    fresh = [row for row in labelled if _fresh_query(row.query)]
    fresh_positives, fresh_gained, fresh_lost, _ = _identity_counts(fresh)
    h3 = {
        "id_gain_at_least_5pp": (
            fresh_positives > 0 and 20 * (fresh_gained - fresh_lost) >= fresh_positives
            if fresh
            else None
        ),
        "no_new_false_or_lost_correct": new_false == 0 and lost == 0,
        "prior_ids_and_gate_validated": True,
    }
    report: dict[str, object] = {
        "passed": all(value is not False for value in h3.values()),
        "checks": h3,
        "positive_queries": positives,
        "gained_correct": gained,
        "lost_correct": lost,
        "new_false": new_false,
        "correct_id_gain": _rate(gained - lost, positives),
    }
    if fresh and len(fresh) < len(labelled):
        report["fresh_identity_gain"] = {
            "positive_queries": fresh_positives,
            "gained_correct": fresh_gained,
            "lost_correct": fresh_lost,
            "correct_id_gain": _rate(fresh_gained - fresh_lost, fresh_positives),
        }
    return report


def _protocol_checks(
    rows: list[_StudyRow[_RecoveryDecision]], pairs: list[_MatchedPair]
) -> dict[str, object]:
    h4 = {
        "p95_at_most_twice": _cost_report(rows, pairs)["p95_at_most_twice"] is True,
        "mask_trace_unchanged": True,
        "all_pairs_and_costs_reconciled": True,
    }
    return {
        **_pair_protocol_checks(pairs),
        "H3": _identity_protocol_check(rows),
        "H4_cost_and_trace": {"passed": all(h4.values()), "checks": h4},
    }


def _summary(
    rows: list[_StudyRow[_RecoveryDecision]], pairs: list[_MatchedPair]
) -> dict[str, object]:
    return {
        "queries": len(rows),
        "physical_identity_truth_available": False,
        "methods": {
            method: _method_summary(rows, method, baseline_method="v20_selective")
            for method in METHODS
        },
        "cross_view_evidence": _compare_pairs(pairs),
        "fresh_condition_evidence": {
            mode: _compare_pairs(_mode_pairs(pairs, mode)) for mode in FRESH_MODES
        },
        "fresh_visibility_evidence": {
            "small_native_roi": _compare_pairs(
                [
                    pair
                    for pair in pairs
                    if pair.condition is not None and pair.condition.small_roi
                ]
            ),
            "true_partial": _compare_pairs(
                [
                    pair
                    for pair in pairs
                    if pair.condition is not None and pair.condition.partial
                ]
            ),
            "identical_twins": _compare_pairs(
                [
                    pair
                    for pair in pairs
                    if pair.condition is not None and pair.condition.identical_twin
                ]
            ),
        },
        "selective_gate": _selective_gate(rows, pairs),
        "paired_selective_identity_comparison": _identity_comparison(
            rows, "v20_selective", "v21_selective"
        ),
        "cost": _cost_report(rows, pairs),
        "v21_protocol_checks": _protocol_checks(rows, pairs),
        "mask_trace_unchanged": True,
    }


def evaluate_spatial_evidence_study(
    queries: list[ForegroundQuery],
    baseline_decisions: list[PartialMaskDecision],
    baseline_pairs: list[PartialEvidencePair],
    baseline_costs: list[PairCost],
    spatial_decisions: list[SpatialEvidenceDecision],
    spatial_pairs: list[SpatialEvidencePair],
    labels: list[ROILabel] | None = None,
    fixture_pair_conditions: list[FixturePairCondition] | None = None,
    oracle_spatial_pairs: list[OracleSpatialPair] | None = None,
) -> dict[str, object]:
    """Independently match V21 receipts against all validated V20 evidence."""
    rows = _index_study_rows(
        queries,
        baseline_decisions,
        labels,
        methods_in_study=BASELINE_METHODS,
        primary=BASELINE_PRIMARY,
        validate_stages=_validate_stages,
        baseline_method="v19_local",
    )
    if any(row.query.data_kind == "physical" and row.label is not None for row in rows):
        raise ValueError("physical labels are unavailable for this offline study")
    baseline = _index_pairs(rows, baseline_pairs, baseline_costs)
    conditions = _index_conditions(rows, fixture_pair_conditions or [])
    joined, pairs = _index_spatial(
        rows, baseline, spatial_decisions, spatial_pairs, conditions
    )

    oracle = (
        _index_oracle(rows, pairs, oracle_spatial_pairs)
        if oracle_spatial_pairs is not None
        else None
    )

    def summarize(group: list[_StudyRow[_RecoveryDecision]]) -> dict[str, object]:
        report = _summary(
            group, [pair for row in group for pair in pairs[row.query.query_id]]
        )
        if oracle is not None:
            diagnosis = [pair for row in group for pair in oracle[row.query.query_id]]
            ids = {row.query.query_id for row in group}
            assert oracle_spatial_pairs is not None
            report["oracle_diagnostic"] = {
                "cross_view_evidence": _compare_pairs(diagnosis),
                "v20_pair_elapsed_ms": _elapsed_summary(
                    [
                        pair.v20_elapsed_ms
                        for pair in oracle_spatial_pairs
                        if pair.query_id in ids
                    ]
                ),
                "v21_pair_elapsed_ms": _elapsed_summary(
                    [
                        pair.v21_elapsed_ms
                        for pair in oracle_spatial_pairs
                        if pair.query_id in ids
                    ]
                ),
                "selection_or_primary_metrics_affected": False,
            }
        return report

    return _group_report(joined, METHODS, summarize)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, help="Additional trusted evidence directory"
    )
    parser.add_argument("--queries", type=Path, required=True)
    parser.add_argument("--decisions", type=Path, required=True)
    parser.add_argument("--stability-pairs", type=Path, required=True)
    parser.add_argument("--stability-costs", type=Path, required=True)
    parser.add_argument("--spatial-decisions", type=Path, required=True)
    parser.add_argument("--spatial-pairs", type=Path, required=True)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--fixture-pair-conditions", type=Path)
    parser.add_argument("--oracle-spatial-pairs", type=Path)
    parser.add_argument("--output", type=Path, help="Create a new report file")
    args = parser.parse_args(argv)
    try:
        report = evaluate_spatial_evidence_study(
            _load(args.queries, ForegroundQuery, args.root),
            _load(args.decisions, PartialMaskDecision, args.root),
            _load(args.stability_pairs, PartialEvidencePair, args.root),
            _load(args.stability_costs, PairCost, args.root),
            _load(args.spatial_decisions, SpatialEvidenceDecision, args.root),
            _load(args.spatial_pairs, SpatialEvidencePair, args.root),
            _load(args.labels, ROILabel, args.root) if args.labels else None,
            _load(args.fixture_pair_conditions, FixturePairCondition, args.root)
            if args.fixture_pair_conditions
            else None,
            _load(args.oracle_spatial_pairs, OracleSpatialPair, args.root)
            if args.oracle_spatial_pairs
            else None,
        )
        rendered = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    except (OSError, ValueError):
        print("Invalid spatial evidence study inputs.", file=sys.stderr)
        return 2
    if args.output:
        try:
            write_new_report(args.output, rendered, args.root)
        except (OSError, ValueError):
            print("Cannot write spatial evidence study report.", file=sys.stderr)
            return 2
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
