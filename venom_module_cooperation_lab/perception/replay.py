"""Event-driven, offline replay. Times are monotonic milliseconds on one host."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from math import isfinite

from . import DecisionV1, Exposure, ObservationV1, RequestV1, Source, Zone


@dataclass(frozen=True)
class Trace:
    request: RequestV1
    strategy: str
    frames: tuple[ObservationV1, ...]
    decisions: tuple[DecisionV1, ...]
    status: str
    cost: float


@dataclass(frozen=True)
class Evidence:
    """Policy view deliberately excludes episode, session and recording metadata."""

    source: Source
    origin_id: str
    received_ms: float
    age_floor_ms: float | None
    exposure: Exposure | None
    quality: str
    calibrated: bool
    track_id: str | None
    zone: Zone | None
    features: dict[str, float]


def _view(frame: ObservationV1) -> Evidence:
    return Evidence(
        frame.source,
        frame.origin_id,
        frame.received_ms,
        frame.age_floor_ms,
        frame.exposure,
        frame.quality,
        frame.calibration_id is not None,
        frame.track_id,
        frame.zone,
        frame.features.copy(),
    )


type Policy = Callable[[float, Evidence | None], DecisionV1 | None]


def _events(
    request: RequestV1, observations: Iterable[ObservationV1], partner_limit: int | None
):
    """At loss, then once per distinct available image. Never sort by device time."""
    yield None
    origins: set[str] = set()
    sequences: dict[str, int] = {}
    for frame in sorted(
        observations,
        key=lambda f: (f.received_ms, f.source == "rider", f.sequence, f.frame_id),
    ):
        stream = request.streams.get(frame.source)
        if (
            frame.episode_id != request.episode_id
            or stream is None
            or not stream.matches(frame)
            or frame.received_ms < request.lost_ms
            or frame.sequence <= sequences.get(frame.source, 0)
            or frame.origin_id in origins
            or (frame.source == request.partner and partner_limit == 0)
        ):
            continue
        if frame.source == request.partner and partner_limit is not None:
            partner_limit -= 1
        origins.add(frame.origin_id)
        sequences[frame.source] = frame.sequence
        yield frame


def _stop(request: RequestV1, now: float, cancelled_ms: float | None) -> str | None:
    if cancelled_ms is not None and cancelled_ms <= min(now, request.deadline_ms):
        return "cancelled"
    if now > request.deadline_ms:
        return "deadline"
    return None


@dataclass
class _Clock:
    request: RequestV1
    cancelled_ms: float | None
    now: float
    cost: float = 0.0
    asked: bool = False
    seen: dict[str, ObservationV1] = field(default_factory=dict)
    decisions: list[DecisionV1] = field(default_factory=list)

    def accept(self, decision: DecisionV1) -> str | None:
        if decision.decided_ms < self.now or not self.seen.keys() >= set(
            decision.origins
        ):
            raise ValueError("non-causal decision")
        self.now = decision.decided_ms
        self.cost += decision.cost
        self.decisions.append(decision)
        if stop := _stop(self.request, self.now, self.cancelled_ms):
            return stop
        if self.cost > self.request.max_cost:
            return "budget"
        if decision.action == "ASK":
            if self.asked:
                raise ValueError("second ASK in one episode")
            self.asked = True
        if decision.action in {"CONFIRM", "ABSTAIN"}:
            return decision.action
        return None

    def step(self, frame: ObservationV1 | None, policy: Policy) -> str | None:
        if frame is not None:
            self.now = max(self.now, frame.received_ms)
        if stop := _stop(self.request, self.now, self.cancelled_ms):
            return stop
        if frame is not None:
            if len(self.seen) >= self.request.max_frames:
                return "budget"
            self.seen[frame.origin_id] = frame
        decision = policy(self.now, _view(frame) if frame else None)
        return self.accept(decision) if decision is not None else None

    def run(
        self,
        observations: Iterable[ObservationV1],
        policy: Policy,
        partner_limit: int | None,
    ) -> str:
        for frame in _events(self.request, observations, partner_limit):
            if status := self.step(frame, policy):
                return status
        return (
            _stop(self.request, self.request.deadline_ms, self.cancelled_ms)
            or "no_decision"
        )


def _partner_option[T](
    request: RequestV1, option: T | None, legacy: T | None
) -> T | None:
    if legacy is None:
        return option
    if option is not None or request.partner == "xiaomi":
        raise ValueError("Loona option conflicts with partner or generic option")
    return legacy


def _frame_limit(
    request: RequestV1, limit: int | None, legacy: int | None
) -> int | None:
    value = _partner_option(request, limit, legacy)
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError("invalid partner frame limit")
    return value


def replay(
    request: RequestV1,
    strategy: str,
    observations: Iterable[ObservationV1],
    policy: Policy,
    *,
    cancelled_ms: float | None = None,
    partner_limit: int | None = None,
    loona_limit: int | None = None,
) -> Trace:
    """One fresh policy per episode. Charge each invocation's incremental cost."""
    if cancelled_ms is not None and (cancelled_ms < 0 or not isfinite(cancelled_ms)):
        raise ValueError("invalid cancellation timestamp")
    partner_limit = _frame_limit(request, partner_limit, loona_limit)
    clock = _Clock(request, cancelled_ms, request.lost_ms)
    status = clock.run(observations, policy, partner_limit)
    return Trace(
        request,
        strategy,
        tuple(clock.seen.values()),
        tuple(clock.decisions),
        status,
        clock.cost,
    )
