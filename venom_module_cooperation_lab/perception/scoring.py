"""Private labels enter only here, after the policy has finished."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from . import DecisionV1, GroundTruthV1, ObservationV1, Partner, RequestV1, Source
from .replay import Trace


@dataclass(frozen=True)
class Score:
    episode_id: str
    strategy: str
    outcome: str
    resolvable: bool
    disagreement: bool
    cost: float
    decided_ms: float | None = None
    last_seen_rider_ms: float | None = None
    last_seen_team_ms: float | None = None


def _supports(
    frame: ObservationV1,
    decision: DecisionV1,
    trace: Trace,
    truth: GroundTruthV1,
) -> bool:
    window = frame.exposure
    if not window or window.min_ms < trace.request.lost_ms:
        return False
    label = truth.at(window.min_ms)
    return (
        decision.decided_ms - window.min_ms <= trace.request.max_age_ms
        and truth.identity_by_origin.get(frame.origin_id) == truth.instance_id
        and not label.substitution
        and frame.quality == "good"
        and frame.calibration_id is not None
        and frame.zone == decision.zone == label.zone
        and label.resolvable
        and frame.source in label.visible
        and label == truth.at(decision.decided_ms)
    )


def _last_seen(
    evidence: list[ObservationV1], source: Source | None = None
) -> float | None:
    return max(
        (
            f.exposure.min_ms
            for f in evidence
            if f.exposure and (source is None or f.source == source)
        ),
        default=None,
    )


def score(trace: Trace, truth: GroundTruthV1) -> Score:
    request = trace.request
    if request.episode_id != truth.episode_id:
        raise ValueError("unmatched ground truth")
    truth.validate_sources(request)
    labels = [truth.at(request.lost_ms)] + [
        label
        for label in truth.timeline
        if request.lost_ms < label.from_ms <= request.deadline_ms
    ]
    resolvable = any(
        label.resolvable and label.zone and label.visible and not label.substitution
        for label in labels
    )

    def result(
        outcome: str,
        at: float | None = None,
        evidence: list[ObservationV1] | None = None,
    ) -> Score:
        return Score(
            truth.episode_id,
            trace.strategy,
            outcome,
            resolvable,
            truth.disagreement,
            trace.cost,
            at,
            _last_seen(evidence or [], "rider"),
            _last_seen(evidence or []),
        )

    if trace.status not in {"CONFIRM", "ABSTAIN"}:
        return result(trace.status)
    decision = trace.decisions[-1]
    at = decision.decided_ms
    if trace.status == "ABSTAIN":
        return result("unnecessary_abstention" if resolvable else "abstention", at)
    label = truth.at(at)
    if not label.resolvable or label.zone is None:
        return result("unjustified", at)
    if decision.instance_id != truth.instance_id or decision.zone != label.zone:
        return result("wrong", at)
    evidence = [f for f in trace.frames if f.origin_id in decision.origins]
    if len(evidence) != len(decision.origins) or not all(
        _supports(f, decision, trace, truth) for f in evidence
    ):
        return result("unjustified", at)
    return result("recovered", at, evidence)


@dataclass(frozen=True)
class Summary:
    episodes: tuple[Score, ...]
    recovered: int
    recovery_rate: float | None
    precision: float | None


def summarize(
    truths: Mapping[str, GroundTruthV1],
    strategies: set[str],
    traces: Iterable[Trace],
) -> dict[str, Summary]:
    """Fail closed on duplicate, extra or missing cells of a paired study."""
    cells: dict[tuple[str, str], Score] = {}
    windows: dict[str, RequestV1] = {}
    partners: set[Partner] = set()
    for trace in traces:
        request = trace.request
        episode = request.episode_id
        if request.partner is not None:
            partners.add(request.partner)
        if len(partners) > 1:
            raise ValueError("mixed partners in one study")
        prior = windows.setdefault(episode, request)
        if prior.model_dump(exclude={"request_id", "reason"}) != request.model_dump(
            exclude={"request_id", "reason"}
        ):
            raise ValueError("inconsistent paired target, streams or limits")
        key = (episode, trace.strategy)
        if key in cells or episode not in truths or trace.strategy not in strategies:
            raise ValueError("duplicate or unexpected variant")
        cells[key] = score(trace, truths[episode])
    if not cells or len(cells) != len(truths) * len(strategies):
        raise ValueError("incomplete study")
    summaries = {}
    for strategy in sorted(strategies):
        rows = tuple(cells[ep, strategy] for ep in sorted(truths))
        recovered = sum(row.outcome == "recovered" for row in rows)
        eligible = sum(row.resolvable for row in rows)
        confirmed = recovered + sum(
            row.outcome in {"wrong", "unjustified"} for row in rows
        )
        summaries[strategy] = Summary(
            rows,
            recovered,
            recovered / eligible if eligible else None,
            recovered / confirmed if confirmed else None,
        )
    return summaries
