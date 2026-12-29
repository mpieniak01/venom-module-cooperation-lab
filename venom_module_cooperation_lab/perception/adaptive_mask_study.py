"""Paired V18 adaptive-mask recovery study on offline metadata."""

import sys
from collections import Counter
from statistics import mean
from typing import Annotated, ClassVar, Literal, Self

from pydantic import Field, model_validator

from . import Id, Record
from .contrastive_study import _EvidenceDecision, _method_summary, _veto_summary
from .foreground_roi import ForegroundQuery
from .identity import _elapsed_summary, _rate
from .mask_study import (
    _group_report,
    _index_study_rows,
    _study_cli,
    _StudyRow,
    bounded_cohort,
)
from .paired_roi import ROILabel, _outcome

Method = Literal["v17_local", "v17_selective", "v18_local", "v18_selective", "oracle"]
PRIMARY: tuple[Method, ...] = (
    "v17_local",
    "v17_selective",
    "v18_local",
    "v18_selective",
)
METHODS: tuple[Method, ...] = (*PRIMARY, "oracle")
LOCAL_METHODS = {"v17_local", "v18_local"}
CONTEXT_METHODS = {"v17_selective", "v18_selective", "oracle"}
STOP_STATUSES = {"reference_unavailable", "candidate_missing", "candidate_unavailable"}
Count = Annotated[int, Field(ge=0, le=5)]
RegionIds = Annotated[tuple[Id | None, ...], Field(max_length=5)]
WorkPixels = Annotated[int, Field(ge=0, le=384 * 384)]
MaskDigest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Fraction = Annotated[float, Field(ge=0, le=1)]
MIN_QUALIFYING_IOU = 0.5


class AdaptiveMaskRegion(Record):
    candidate_id: Id | None
    status: Literal["estimated", "ambiguous", "unavailable"]
    fallback_attempted: bool
    fallback_work_pixels: WorkPixels
    mask_digest: MaskDigest | None
    truth_available: bool
    iou: Fraction | None

    @model_validator(mode="after")
    def check_region(self) -> Self:
        estimated = self.status == "estimated"
        if estimated != (self.mask_digest is not None):
            raise ValueError("estimated region requires a mask digest")
        if self.fallback_attempted != (self.fallback_work_pixels > 0):
            raise ValueError("region work must agree with the fallback attempt")
        if (estimated and self.truth_available) != (self.iou is not None):
            raise ValueError("IoU requires both an estimate and independent mask truth")
        return self

    @property
    def recovered(self) -> bool:
        return self.fallback_attempted and self.status == "estimated"

    @property
    def qualifying(self) -> bool:
        return self.iou is not None and self.iou >= MIN_QUALIFYING_IOU


class _RecoveryDecision(_EvidenceDecision):
    local_methods: ClassVar[set[str]]
    context_methods: ClassVar[set[str]]
    fallback_attempts: Count
    fallback_region_ids: RegionIds
    mask_recovered: Count
    recovered_region_ids: RegionIds
    context_evaluated: bool
    regions: Annotated[tuple[AdaptiveMaskRegion, ...], Field(max_length=5)]

    @model_validator(mode="after")
    def check_stages(self) -> Self:
        if len({item.candidate_id for item in self.regions}) != len(self.regions):
            raise ValueError("duplicate detector region")
        attempted = {
            item.candidate_id for item in self.regions if item.fallback_attempted
        }
        recovered = {item.candidate_id for item in self.regions if item.recovered}
        if (
            set(self.fallback_region_ids) != attempted
            or len(self.fallback_region_ids) != self.fallback_attempts
            or len(attempted) != self.fallback_attempts
        ):
            raise ValueError("fallback IDs and count must match region attempts")
        if (
            set(self.recovered_region_ids) != recovered
            or len(self.recovered_region_ids) != self.mask_recovered
            or len(recovered) != self.mask_recovered
        ):
            raise ValueError(
                "recovered IDs and count must match accepted region attempts"
            )
        if self.method in self.local_methods and self.context_evaluated:
            raise ValueError("local methods cannot evaluate context")
        if (
            self.method in self.context_methods
            and self.status == "supported"
            and not self.context_evaluated
        ):
            raise ValueError("context methods require context for a selection")
        if self.status == "supported" and any(
            item.status != "estimated" for item in self.regions
        ):
            raise ValueError(
                "selection requires masks for the complete detector cohort"
            )
        if self.method == "oracle":
            self._check_oracle()
        return self

    def _check_oracle(self) -> None:
        for region in self.regions:
            if region.fallback_attempted:
                raise ValueError("oracle cannot attempt mask recovery")
            expected = "estimated" if region.truth_available else "unavailable"
            if region.status != expected or (
                region.truth_available and region.iou != 1
            ):
                raise ValueError(
                    "oracle masks must reproduce available generator truth"
                )

    def validate_query(self, query: ForegroundQuery) -> None:
        super().validate_query(query)
        if self.regions:
            expected = {None, *(item.candidate_id for item in query.candidates)}
            if (
                not bounded_cohort(query)
                or {item.candidate_id for item in self.regions} != expected
            ):
                raise ValueError("regions must cover the bounded detector cohort")
        elif self.status not in STOP_STATUSES or self.context_evaluated:
            raise ValueError("empty region trace is only valid for an early stop")
        if query.data_kind == "physical" and any(
            item.truth_available for item in self.regions
        ):
            raise ValueError("physical mask truth is unavailable for this study")


class AdaptiveMaskDecision(_RecoveryDecision):
    method: Method
    local_methods = LOCAL_METHODS
    context_methods = CONTEXT_METHODS


def _by_region(decision: _RecoveryDecision) -> dict[str | None, AdaptiveMaskRegion]:
    return {item.candidate_id: item for item in decision.regions}


def _validate_pair(local: _RecoveryDecision, selective: _RecoveryDecision) -> None:
    if _by_region(local) != _by_region(selective):
        raise ValueError("local and selective variants must share the same mask trace")
    if selective.context_evaluated != (local.status == "supported"):
        raise ValueError("context must run only on a unique local proposal")
    if (
        selective.candidate_id is not None
        and selective.candidate_id != local.candidate_id
    ):
        raise ValueError("context veto cannot promote or change a local selection")
    if not selective.context_evaluated and selective.status != local.status:
        raise ValueError("skipped context cannot change the local decision")


def _validate_recovery(
    before: AdaptiveMaskRegion,
    after: AdaptiveMaskRegion,
    *,
    previous_stage: str = "V17",
    stage: str = "V18",
    attempt: str = "an adaptive attempt",
) -> None:
    if before.truth_available != after.truth_available:
        raise ValueError("mask truth availability must agree across paired methods")
    if before.status != "unavailable":
        if after.fallback_attempted or (
            before.status,
            before.mask_digest,
            before.iou,
        ) != (after.status, after.mask_digest, after.iou):
            raise ValueError(
                f"{stage} must preserve estimated or ambiguous {previous_stage} regions"
            )
    elif not after.fallback_attempted and after.status != before.status:
        raise ValueError(f"mask status cannot change without {attempt}")


def _validate_stages(methods: dict[str, AdaptiveMaskDecision]) -> None:
    for old, new in (("v17_local", "v17_selective"), ("v18_local", "v18_selective")):
        _validate_pair(methods[old], methods[new])
    previous, adaptive = (
        _by_region(methods["v17_local"]),
        _by_region(methods["v18_local"]),
    )
    if previous.keys() != adaptive.keys():
        raise ValueError("V17 and V18 must process the same detector regions")
    if not previous and len({decision.status for decision in methods.values()}) != 1:
        raise ValueError("all methods must agree on an early detector stop")
    for candidate_id, before in previous.items():
        _validate_recovery(before, adaptive[candidate_id])
    if "oracle" in methods:
        oracle = _by_region(methods["oracle"])
        if previous.keys() != oracle.keys() or any(
            before.truth_available != oracle[candidate_id].truth_available
            for candidate_id, before in previous.items()
        ):
            raise ValueError("generator truth must cover the same declared mask cohort")


def _mask_quality[DecisionT: _RecoveryDecision](
    decisions: list[DecisionT],
) -> dict[str, object]:
    regions = [item for decision in decisions for item in decision.regions]
    measured = [item.iou for item in regions if item.iou is not None]
    known = sum(item.truth_available for item in regions)
    qualified = sum(item.qualifying for item in regions)
    accepted = sum(item.status == "estimated" for item in regions)
    attempts = sum(item.fallback_attempted for item in regions)
    recovered = sum(item.recovered for item in regions)
    return {
        "regions": len(regions),
        "status_counts": dict(Counter(item.status for item in regions)),
        "available_masks": accepted,
        "available_mask_rate": _rate(accepted, len(regions)),
        "fallback_attempts": attempts,
        "fallback_masks_accepted": recovered,
        "fallback_acceptance_rate": _rate(recovered, attempts),
        "fallback_work_pixels": sum(item.fallback_work_pixels for item in regions),
        "context_evaluations": sum(item.context_evaluated for item in decisions),
        "truth_bearing_regions": known,
        "measured_masks": len(measured),
        "iou": _elapsed_summary(measured) if known else None,
        "mean_iou_available": mean(measured) if measured else None,
        "qualifying_iou_masks": qualified if known else None,
        "qualifying_coverage": _rate(qualified, known),
        "qualifying_precision": _rate(qualified, len(measured)),
    }


def _recovery_summary[DecisionT: _RecoveryDecision](
    rows: list[_StudyRow[DecisionT]],
    *,
    baseline: str = "v17_local",
    method: str = "v18_local",
    stage: str = "adaptive",
) -> dict[str, object]:
    eligible: list[AdaptiveMaskRegion] = []
    for row in rows:
        previous = _by_region(row.decisions[baseline])
        eligible.extend(
            after
            for candidate_id, after in _by_region(row.decisions[method]).items()
            if previous[candidate_id].status == "unavailable"
        )
    attempted = [item for item in eligible if item.fallback_attempted]
    recovered = [item for item in attempted if item.recovered]
    known = [item for item in eligible if item.truth_available]
    measured = [item for item in recovered if item.iou is not None]
    qualifying = sum(item.qualifying for item in measured)
    attempted_known = sum(item.truth_available for item in attempted)
    return {
        "previously_unavailable_regions": len(eligible),
        f"{stage}_attempts": len(attempted),
        "newly_accepted_masks": len(recovered),
        "truth_bearing_previously_unavailable_regions": len(known),
        f"truth_bearing_{stage}_attempts": attempted_known,
        "newly_accepted_truth_bearing_masks": len(measured),
        "newly_accepted_masks_without_truth": len(recovered) - len(measured),
        "qualifying_recoveries": qualifying if known else None,
        "qualifying_recovery_rate": _rate(qualifying, len(known)),
        "qualifying_recovery_rate_attempted": _rate(qualifying, attempted_known),
        "newly_accepted_mask_precision": _rate(qualifying, len(measured)),
        "newly_accepted_mask_iou": _elapsed_summary(
            [item.iou for item in measured if item.iou is not None]
        )
        if known
        else None,
    }


def _false_selection_changes[DecisionT: _RecoveryDecision](
    rows: list[_StudyRow[DecisionT]], before: str, after: str
) -> dict[str, object] | None:
    if not rows:
        return None
    introduced = []
    removed = []
    false_outcomes = {"wrong", "unjustified"}
    for row in rows:
        if row.label is None:
            continue
        old, new = row.decisions[before], row.decisions[after]
        was_false = _outcome(old.as_baseline(), row.label) in false_outcomes
        is_false = _outcome(new.as_baseline(), row.label) in false_outcomes
        changed_id = old.candidate_id != new.candidate_id
        if is_false and (not was_false or changed_id):
            introduced.append(row.query.query_id)
        if was_false and (not is_false or changed_id):
            removed.append(row.query.query_id)
    return {
        "introduced_false_selections": len(introduced),
        "introduced_false_selection_query_ids": sorted(introduced),
        "removed_false_selections": len(removed),
        "removed_false_selection_query_ids": sorted(removed),
    }


def _identity_comparison[DecisionT: _RecoveryDecision](
    rows: list[_StudyRow[DecisionT]], before: str, after: str
) -> dict[str, object]:
    return {
        "synthetic": _false_selection_changes(
            [row for row in rows if row.query.data_kind == "synthetic"], before, after
        ),
        "physical": _false_selection_changes(
            [row for row in rows if row.physical_truth], before, after
        ),
    }


def _summary(rows: list[_StudyRow[AdaptiveMaskDecision]]) -> dict[str, object]:
    methods = {}
    for method in METHODS:
        cohort = [row for row in rows if method in row.decisions]
        if not cohort:
            continue
        baseline = "v17_local" if method in LOCAL_METHODS else "v17_selective"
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
        "adaptive_recovery": _recovery_summary(rows),
        "paired_local_identity_comparison": _identity_comparison(
            rows, "v17_local", "v18_local"
        ),
        "paired_selective_identity_comparison": _identity_comparison(
            rows, "v17_selective", "v18_selective"
        ),
        "v17_context_comparison": _veto_summary(rows, "v17_local", "v17_selective"),
        "v18_context_comparison": _veto_summary(rows, "v18_local", "v18_selective"),
    }


def evaluate_adaptive_mask_study(
    queries: list[ForegroundQuery],
    decisions: list[AdaptiveMaskDecision],
    labels: list[ROILabel] | None = None,
) -> dict[str, object]:
    """Evaluate equal detector cohorts, mask lineage and independent labels."""
    rows = _index_study_rows(
        queries,
        decisions,
        labels,
        methods_in_study=METHODS,
        primary=PRIMARY,
        validate_stages=_validate_stages,
        baseline_method="v17_local",
    )
    return _group_report(rows, METHODS, _summary)


def main(argv: list[str] | None = None) -> int:
    return _study_cli(
        argv,
        description=__doc__,
        study="adaptive mask",
        model=AdaptiveMaskDecision,
        evaluate=evaluate_adaptive_mask_study,
    )


if __name__ == "__main__":
    sys.exit(main())
