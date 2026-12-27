"""Offline cross-camera replay contracts. No camera or model dependencies."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Source = Literal["loona", "rider"]
Zone = Literal["A", "B", "C"]
Id = Annotated[str, Field(min_length=1, pattern=r"\S")]
NonNegative = Annotated[float, Field(ge=0)]


class Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False
    )


class V1(Record):
    version: Annotated[int, Field(ge=1, le=1)]


class Exposure(Record):
    min_ms: NonNegative
    max_ms: NonNegative
    method: Literal["optical"]
    uncertainty_ms: NonNegative

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.max_ms < self.min_ms:
            raise ValueError("inverted exposure")
        return self


class ObservationV1(V1):
    episode_id: Id
    source: Source
    session_id: Id
    epoch: Id
    pipeline_revision: Id
    frame_id: Id
    origin_id: Id
    sequence: int = Field(ge=1)
    clock: Id
    time_kind: Literal["capture", "publication", "unknown"]
    source_ms: NonNegative | None
    age_floor_ms: NonNegative | None
    received_ms: NonNegative
    exposure: Exposure | None
    quality: Literal["unknown", "poor", "good"]
    profile: Id | None
    model_version: Id | None
    calibration_id: Id | None
    track_id: Id | None
    zone: Zone | None
    features: dict[Id, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def causal(self) -> Self:
        if self.exposure and self.exposure.max_ms > self.received_ms:
            raise ValueError("exposure exceeds reception time")
        if (
            self.exposure
            and self.age_floor_ms is not None
            and self.age_floor_ms > self.received_ms - self.exposure.min_ms
        ):
            raise ValueError("age floor contradicts exposure interval")
        return self


class Stream(Record):
    session_id: Id
    epoch: Id
    pipeline_revision: Id

    def matches(self, frame: ObservationV1) -> bool:
        return (
            self.session_id == frame.session_id
            and self.epoch == frame.epoch
            and self.pipeline_revision == frame.pipeline_revision
        )


class RequestV1(V1):
    episode_id: Id
    request_id: Id
    target_id: Id
    target_epoch: Id
    streams: dict[Source, Stream] = Field(min_length=1)
    lost_ms: NonNegative
    deadline_ms: NonNegative
    max_frames: int = Field(ge=0)
    max_cost: NonNegative
    max_age_ms: NonNegative
    reason: Id

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.deadline_ms <= self.lost_ms:
            raise ValueError("deadline must follow loss")
        return self


class DecisionV1(V1):
    action: Literal["WAIT", "ASK", "CONFIRM", "ABSTAIN"]
    decided_ms: NonNegative
    cost: NonNegative
    reason: Id
    origins: tuple[Id, ...] = ()
    instance_id: Id | None = None
    zone: Zone | None = None

    @model_validator(mode="after")
    def check_confirmation(self) -> Self:
        if len(set(self.origins)) != len(self.origins):
            raise ValueError("duplicate evidence")
        if self.action == "CONFIRM":
            if not (self.instance_id and self.zone and self.origins):
                raise ValueError("confirmation needs identity, zone and evidence")
        elif self.instance_id or self.zone:
            raise ValueError("only confirmations may assign identity or zone")
        return self


class Label(Record):
    from_ms: NonNegative
    zone: Zone | None
    visible: tuple[Source, ...]
    substitution: bool
    resolvable: bool


class GroundTruthV1(V1):
    episode_id: Id
    instance_id: Id
    identity_by_origin: dict[Id, Id]
    timeline: tuple[Label, ...] = Field(min_length=1)
    label_source: Id
    disagreement: bool

    @model_validator(mode="after")
    def chronological(self) -> Self:
        times = [label.from_ms for label in self.timeline]
        if times != sorted(set(times)):
            raise ValueError("truth labels must be strictly chronological")
        return self

    def at(self, time_ms: float) -> Label:
        for label in reversed(self.timeline):
            if label.from_ms <= time_ms:
                return label
        raise ValueError("truth timeline does not cover loss")
