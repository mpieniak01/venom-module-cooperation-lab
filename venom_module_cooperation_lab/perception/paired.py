"""One offline paired comparison. No capture, inference or hardware measurements."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from math import isfinite
from typing import Literal, Self

from pydantic import model_validator

from . import (
    DecisionV1,
    GroundTruthV1,
    Id,
    NonNegative,
    ObservationV1,
    Record,
    RequestV1,
    Source,
)
from .replay import Evidence, Trace, _events, replay
from .scoring import Score, score

type Variant = Literal["A", "B", "C"]
type Judge = Callable[[float, Evidence | None], DecisionV1]
type Factory = Callable[[RequestV1], Judge]


class Episode(Record):
    request: RequestV1
    rider: tuple[ObservationV1, ...]
    loona: tuple[ObservationV1, ...]
    truth: GroundTruthV1
    parent_id: Id | None = None
    cancelled_ms: NonNegative | None = None

    @model_validator(mode="after")
    def bound(self) -> Self:
        episode_id = self.request.episode_id
        if self.truth.episode_id != episode_id or self.parent_id == episode_id:
            raise ValueError("invalid episode or parent")
        for source, frames in (("rider", self.rider), ("loona", self.loona)):
            for frame in frames:
                if frame.source != source or frame.episode_id != episode_id:
                    raise ValueError("misrouted observation")
        return self

    def perturb(
        self, child_id: str, *, delay_ms: float = 0, duplicate: bool = False
    ) -> Self:
        """Replay a copy with transport faults only on the secondary camera."""
        if not isfinite(delay_ms) or delay_ms < 0:
            raise ValueError("invalid delay")
        if not duplicate and not delay_ms:
            raise ValueError("choose a fault")
        update = {"episode_id": child_id}
        copies = []
        for original in self.loona:
            values = original.model_dump() | update
            values["received_ms"] += delay_ms
            if original.age_floor_ms is not None:
                values["age_floor_ms"] += delay_ms
            frame = ObservationV1.model_validate(values)
            copies.append(frame)
            if duplicate:
                copies.append(frame.model_copy(deep=True))
        return type(self)(
            request=RequestV1.model_validate(self.request.model_dump() | update),
            rider=tuple(f.model_copy(update=update, deep=True) for f in self.rider),
            loona=tuple(copies),
            truth=self.truth.model_copy(update=update, deep=True),
            parent_id=self.request.episode_id,
            cancelled_ms=self.cancelled_ms,
        )


@dataclass(frozen=True)
class Call:
    source: Source | None
    origin_id: str | None
    availability_ms: float
    queued_ms: float
    execution_ms: float
    decision: DecisionV1


@dataclass(frozen=True)
class Run:
    trace: Trace
    score: Score
    calls: tuple[Call, ...]


@dataclass(frozen=True)
class Delta:
    recovery: int
    cost: float
    recovery_ms: float | None


@dataclass(frozen=True)
class Monitoring:
    """Fixed-rate model of all admissible Loona arrivals, independent of decisions."""

    frames: int
    after_decision_frames: int
    cost: float | None
    after_decision_cost: float | None


@dataclass(frozen=True)
class Comparison:
    episode_id: str
    parent_id: str | None
    runs: dict[Variant, Run]
    deltas: dict[str, Delta]
    monitoring_b: Monitoring
    measurement: Literal["simulated_metadata"] = field(
        default="simulated_metadata", init=False
    )


def _observations(
    episode: Episode,
    variant: Variant,
    calls: list[Call],
    loona_limit: int,
) -> Iterator[ObservationV1]:
    """Lazy: replay consumes the loss event before it asks for any observations."""
    yield from episode.rider
    if variant == "A" or (variant == "C" and loona_limit == 0):
        return
    if variant == "B":
        yield from episode.loona
        return
    if not calls or calls[0].decision.action != "ASK":
        raise RuntimeError("Loona access denied before ASK")
    ready = calls[0].decision.decided_ms
    yield from (frame for frame in episode.loona if frame.received_ms > ready)


def _finalize(trace: Trace, calls: list[Call], judge: Judge) -> Trace:
    """Optional V05 convention: a cost-free refusal exactly at the deadline."""
    deadline = trace.request.deadline_ms
    refusal = judge(deadline, None)
    if (
        refusal.action != "ABSTAIN"
        or refusal.decided_ms != deadline
        or refusal.cost != 0
        or not {frame.origin_id for frame in trace.frames}.issuperset(refusal.origins)
    ):
        raise ValueError("expected a free, causal ABSTAIN at deadline")
    calls.append(Call(None, None, deadline - trace.request.lost_ms, 0, 0, refusal))
    return Trace(
        request=trace.request,
        strategy=trace.strategy,
        frames=trace.frames,
        decisions=(*trace.decisions, refusal),
        status="ABSTAIN",
        cost=trace.cost,
    )


def _decide(
    now: float,
    frame: Evidence | None,
    variant: Variant,
    judge: Judge,
    ask_ms: float,
    ask_cost: float,
) -> DecisionV1 | None:
    if frame is None:
        if variant != "C":
            return None
        return DecisionV1(
            version=1,
            action="ASK",
            decided_ms=now + ask_ms,
            cost=ask_cost,
            reason="immediate_on_loss",
        )
    decision = judge(now, frame)
    if decision.action == "ASK":
        raise ValueError("only the acquisition strategy may ASK")
    return decision


def _recording_step(
    request: RequestV1,
    variant: Variant,
    judge: Judge,
    calls: list[Call],
    ask_ms: float,
    ask_cost: float,
) -> Callable[[float, Evidence | None], DecisionV1 | None]:
    def step(now: float, frame: Evidence | None) -> DecisionV1 | None:
        decision = _decide(now, frame, variant, judge, ask_ms, ask_cost)
        if decision is None:
            return None
        available = frame.received_ms if frame else request.lost_ms
        calls.append(
            Call(
                frame.source if frame else None,
                frame.origin_id if frame else None,
                available - request.lost_ms,
                now - available,
                decision.decided_ms - now,
                decision,
            )
        )
        return decision

    return step


def run_variant(
    episode: Episode,
    variant: Variant,
    policy_factory: Factory,
    *,
    ask_cost: float = 0,
    ask_ms: float = 0,
    loona_limit: int = 3,
    finalize_at_deadline: bool = False,
) -> Run:
    if variant not in ("A", "B", "C"):
        raise ValueError("unknown variant")
    if type(loona_limit) is not int or loona_limit < 0:
        raise ValueError("invalid Loona frame limit")
    if not isfinite(ask_ms) or ask_ms < 0:
        raise ValueError("invalid ASK duration")
    request = episode.request
    judge = policy_factory(request.model_copy(deep=True))
    calls: list[Call] = []

    step = _recording_step(request, variant, judge, calls, ask_ms, ask_cost)

    trace = replay(
        request,
        variant,
        _observations(episode, variant, calls, loona_limit),
        step,
        cancelled_ms=episode.cancelled_ms,
        loona_limit=loona_limit if variant == "C" else None,
    )
    if finalize_at_deadline and trace.status == "no_decision":
        trace = _finalize(trace, calls, judge)
    return Run(trace, score(trace, episode.truth), tuple(calls))


def _delta(new: Score, base: Score) -> Delta:
    difference = int(new.outcome == "recovered") - int(base.outcome == "recovered")
    elapsed = None
    if (
        new.outcome == base.outcome == "recovered"
        and new.decided_ms is not None
        and base.decided_ms is not None
    ):
        elapsed = new.decided_ms - base.decided_ms
    return Delta(difference, new.cost - base.cost, elapsed)


def _monitoring(
    episode: Episode, decided_ms: float | None, unit_cost: float | None
) -> Monitoring:
    # Accounting only, after all variants have stopped. Never feed these frames back.
    arrivals = [
        frame.received_ms
        for frame in _events(episode.request, (*episode.rider, *episode.loona), None)
        if frame is not None
        and frame.source == "loona"
        and frame.received_ms <= episode.request.deadline_ms
        and (episode.cancelled_ms is None or frame.received_ms < episode.cancelled_ms)
    ]
    after = sum(decided_ms is not None and time > decided_ms for time in arrivals)
    return Monitoring(
        len(arrivals),
        after,
        None if unit_cost is None else len(arrivals) * unit_cost,
        None if unit_cost is None else after * unit_cost,
    )


def evaluate(
    episode: Episode,
    policy_factory: Factory,
    *,
    ask_cost: float = 0,
    ask_ms: float = 0,
    loona_limit: int = 3,
    finalize_at_deadline: bool = False,
    loona_unit_cost: float | None = None,
) -> Comparison:
    """Compare B−A, C−A and C−B in the same post-loss window."""
    if loona_unit_cost is not None and (
        loona_unit_cost < 0 or not isfinite(loona_unit_cost)
    ):
        raise ValueError("invalid monitoring unit cost")
    runs: dict[Variant, Run] = {}
    variants: tuple[Variant, ...] = ("A", "B", "C")
    for variant in variants:
        runs[variant] = run_variant(
            episode,
            variant,
            policy_factory,
            ask_cost=ask_cost,
            ask_ms=ask_ms,
            loona_limit=loona_limit,
            finalize_at_deadline=finalize_at_deadline,
        )
    deltas = {
        "B-A": _delta(runs["B"].score, runs["A"].score),
        "C-A": _delta(runs["C"].score, runs["A"].score),
        "C-B": _delta(runs["C"].score, runs["B"].score),
    }
    window = _monitoring(episode, runs["B"].score.decided_ms, loona_unit_cost)
    return Comparison(
        episode.request.episode_id, episode.parent_id, runs, deltas, window
    )
