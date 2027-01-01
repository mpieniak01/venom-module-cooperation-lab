"""M15 trajectory diagnostics in a declared common metric frame (SE(3))."""

import argparse
import hashlib
import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..language.research_cli import limited, write_new_report

Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Coordinate = Annotated[float, Field(ge=-1_000_000, le=1_000_000)]
QuaternionComponent = Annotated[float, Field(ge=-1.000001, le=1.000001)]
Positive = Annotated[float, Field(gt=0, le=1_000_000)]
Coverage = Annotated[float, Field(gt=0, le=1)]
Timestamp = Annotated[int, Field(ge=0, le=2**53 - 1)]
Vector = tuple[Coordinate, Coordinate, Coordinate]
Quaternion = tuple[
    QuaternionComponent, QuaternionComponent, QuaternionComponent, QuaternionComponent
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Pose(Contract):
    sample_id: Identifier
    timestamp_ms: Timestamp
    position_m: Vector
    rotation_xyzw: Quaternion

    @model_validator(mode="after")
    def normalized_rotation(self):
        if not math.isclose(math.hypot(*self.rotation_xyzw), 1, abs_tol=1e-6):
            raise ValueError("unit_quaternion_required")
        return self


class Trajectory(Contract):
    session_id: Identifier
    frame_id: Identifier
    clock_id: Identifier
    source_id: Identifier
    evidence_sha256: Digest
    unit: Literal["m"]
    handedness: Literal["right"]
    pose_convention: Literal["body_to_frame"]
    samples: tuple[Pose, ...] = Field(max_length=10000)

    @model_validator(mode="after")
    def ordered_samples(self):
        if len({sample.sample_id for sample in self.samples}) != len(self.samples):
            raise ValueError("duplicate_sample_id")
        if any(
            right.timestamp_ms <= left.timestamp_ms
            for left, right in zip(self.samples, self.samples[1:], strict=False)
        ):
            raise ValueError("nonmonotonic_sample_time")
        return self


class Limits(Contract):
    """Explicit diagnostic limits, with no default physical acceptance profile."""

    ate_rmse_m: Positive
    ate_max_m: Positive
    ate_rmse_deg: Annotated[float, Field(gt=0, le=180)]
    rpe_rmse_m: Positive
    rpe_rmse_deg: Annotated[float, Field(gt=0, le=180)]
    min_pose_coverage: Coverage
    min_pair_coverage: Coverage
    max_pair_gap_ms: Annotated[int, Field(gt=0, le=1_000_000)]


class EvaluationInput(Contract):
    schema_version: Literal[1] = 1
    reference: Trajectory
    estimate: Trajectory
    limits: Limits

    @model_validator(mode="after")
    def reference_support(self):
        if len(self.reference.samples) < 2:
            raise ValueError("at_least_two_reference_poses_required")
        return self


class Metric(Contract):
    count: int
    rmse: float
    maximum: float


class EvidenceScope(Contract):
    session_id: Identifier
    frame_id: Identifier
    clock_id: Identifier
    source_id: Identifier
    sha256: Digest
    unit: Literal["m"]
    handedness: Literal["right"]
    pose_convention: Literal["body_to_frame"]

    @classmethod
    def from_trajectory(cls, trajectory: Trajectory) -> "EvidenceScope":
        return cls(
            session_id=trajectory.session_id,
            frame_id=trajectory.frame_id,
            clock_id=trajectory.clock_id,
            source_id=trajectory.source_id,
            sha256=trajectory.evidence_sha256,
            unit=trajectory.unit,
            handedness=trajectory.handedness,
            pose_convention=trajectory.pose_convention,
        )


class Evaluation(Contract):
    schema_version: Literal[1] = 1
    qualification_available: Literal[False] = False
    alignment: Literal["none"] = "none"
    association: Literal["exact_id_and_timestamp"] = "exact_id_and_timestamp"
    status: Literal["thresholds_met", "rejected"]
    reasons: tuple[str, ...]
    limits: Limits
    reference: EvidenceScope
    estimate: EvidenceScope
    reference_count: int
    estimate_count: int
    matched_count: int
    unmatched_estimate_count: int
    timestamp_mismatch_count: int
    reference_pair_count: int
    matched_pair_count: int
    reference_gap_count: int
    pose_coverage: float
    pair_coverage: float
    ate_translation_m: Metric | None
    ate_rotation_deg: Metric | None
    rpe_translation_m: Metric | None
    rpe_rotation_deg: Metric | None


def _quat_inverse(q: Quaternion) -> Quaternion:
    norm = math.hypot(*q)
    x, y, z, w = q
    return -x / norm, -y / norm, -z / norm, w / norm


def _quat_mul(a: Quaternion, b: Quaternion) -> Quaternion:
    x, y, z, w = a
    u, v, t, s = b
    return (
        w * u + x * s + y * t - z * v,
        w * v - x * t + y * s + z * u,
        w * t + x * v - y * u + z * s,
        w * s - x * u - y * v - z * t,
    )


def _rotation_error(a: Quaternion, b: Quaternion) -> float:
    x, y, z, w = _quat_mul(_quat_inverse(a), b)
    # Both signs of a unit quaternion represent the same SO(3) rotation.
    return math.degrees(2 * math.atan2(math.hypot(x, y, z), abs(w)))


def _relative(left: Pose, right: Pose) -> tuple[Vector, Quaternion]:
    x, y, z = (
        end - start
        for start, end in zip(left.position_m, right.position_m, strict=True)
    )
    # Rotate the translation into the starting body's coordinates.
    inverse = _quat_inverse(left.rotation_xyzw)
    unit = (-inverse[0], -inverse[1], -inverse[2], inverse[3])
    rotated = _quat_mul(_quat_mul(inverse, (x, y, z, 0.0)), unit)
    return rotated[:3], _quat_mul(inverse, right.rotation_xyzw)


def _metric(values: Sequence[float]) -> Metric | None:
    if not values:
        return None
    return Metric(
        count=len(values),
        rmse=math.sqrt(math.fsum(value**2 for value in values) / len(values)),
        maximum=max(values),
    )


def _metric_reasons(
    ate: Metric | None,
    rotation: Metric | None,
    rpe: Metric | None,
    relative_rotation: Metric | None,
    limits: Limits,
) -> list[str]:
    reasons = []
    if ate is None or rotation is None:
        reasons.append("no_associated_poses")
    else:
        if ate.rmse > limits.ate_rmse_m:
            reasons.append("ate_translation_rmse_exceeded")
        if ate.maximum > limits.ate_max_m:
            reasons.append("ate_translation_max_exceeded")
        if rotation.rmse > limits.ate_rmse_deg:
            reasons.append("ate_rotation_rmse_exceeded")
    if rpe is None or relative_rotation is None:
        reasons.append("no_associated_pairs")
    else:
        if rpe.rmse > limits.rpe_rmse_m:
            reasons.append("rpe_translation_rmse_exceeded")
        if relative_rotation.rmse > limits.rpe_rmse_deg:
            reasons.append("rpe_rotation_rmse_exceeded")
    return reasons


def evaluate(request: EvaluationInput) -> Evaluation:
    reference = request.reference
    estimate = request.estimate
    limits = request.limits
    reasons = [
        reason
        for reason, mismatch in (
            ("session_mismatch", reference.session_id != estimate.session_id),
            ("frame_mismatch", reference.frame_id != estimate.frame_id),
            ("clock_mismatch", reference.clock_id != estimate.clock_id),
            (
                "independent_evidence_missing",
                reference.source_id == estimate.source_id
                or reference.evidence_sha256 == estimate.evidence_sha256,
            ),
        )
        if mismatch
    ]
    reference_by_id = {pose.sample_id: pose for pose in reference.samples}
    mismatches = sum(
        pose.sample_id in reference_by_id
        and reference_by_id[pose.sample_id].timestamp_ms != pose.timestamp_ms
        for pose in estimate.samples
    )
    unmatched = sum(pose.sample_id not in reference_by_id for pose in estimate.samples)
    aligned: dict[str, Pose] = {}
    if not reasons:
        aligned = {
            pose.sample_id: pose
            for pose in estimate.samples
            if pose.sample_id in reference_by_id
            and reference_by_id[pose.sample_id].timestamp_ms == pose.timestamp_ms
        }
    if mismatches:
        reasons.append("timestamp_mismatch")
    if unmatched:
        reasons.append("unexpected_estimate_samples")

    positions, rotations, relative_positions, relative_rotations = [], [], [], []
    for key, observed in aligned.items():
        target = reference_by_id[key]
        positions.append(math.dist(target.position_m, observed.position_m))
        rotations.append(_rotation_error(target.rotation_xyzw, observed.rotation_xyzw))
    gaps = 0
    for left, right in zip(reference.samples, reference.samples[1:], strict=False):
        if right.timestamp_ms - left.timestamp_ms > limits.max_pair_gap_ms:
            gaps += 1
            continue
        if left.sample_id not in aligned or right.sample_id not in aligned:
            continue
        expected_position, expected_rotation = _relative(left, right)
        found_position, found_rotation = _relative(
            aligned[left.sample_id], aligned[right.sample_id]
        )
        relative_positions.append(math.dist(expected_position, found_position))
        relative_rotations.append(_rotation_error(expected_rotation, found_rotation))

    pose_coverage = len(aligned) / len(reference.samples)
    pair_count = len(reference.samples) - 1
    pair_coverage = len(relative_positions) / pair_count
    if gaps:
        reasons.append("reference_time_gap")
    if len(aligned) != len(reference.samples):
        reasons.append("incomplete_pose_coverage")
    if len(relative_positions) != pair_count:
        reasons.append("incomplete_pair_coverage")
    if pose_coverage < limits.min_pose_coverage:
        reasons.append("pose_coverage_below_limit")
    if pair_coverage < limits.min_pair_coverage:
        reasons.append("pair_coverage_below_limit")
    ate, rotation = _metric(positions), _metric(rotations)
    rpe, relative_rotation = _metric(relative_positions), _metric(relative_rotations)
    reasons.extend(_metric_reasons(ate, rotation, rpe, relative_rotation, limits))
    return Evaluation(
        status="rejected" if reasons else "thresholds_met",
        reasons=tuple(reasons),
        limits=limits,
        reference=EvidenceScope.from_trajectory(reference),
        estimate=EvidenceScope.from_trajectory(estimate),
        reference_count=len(reference.samples),
        estimate_count=len(estimate.samples),
        matched_count=len(aligned),
        unmatched_estimate_count=unmatched,
        timestamp_mismatch_count=mismatches,
        reference_pair_count=pair_count,
        matched_pair_count=len(relative_positions),
        reference_gap_count=gaps,
        pose_coverage=pose_coverage,
        pair_coverage=pair_coverage,
        ate_translation_m=ate,
        ate_rotation_deg=rotation,
        rpe_translation_m=rpe,
        rpe_rotation_deg=relative_rotation,
    )


def _yaw(degrees: float) -> Quaternion:
    half_angle = math.radians(degrees) / 2
    return 0.0, 0.0, math.sin(half_angle), math.cos(half_angle)


Paths = Literal["straight", "in_place_turn", "square_loop"]
PATHS: tuple[Paths, ...] = ("straight", "in_place_turn", "square_loop")
SCENARIOS = (
    "exact",
    "small_drift",
    "large_drift",
    "translation_offset",
    "rotation_offset",
    "scale_error",
    "quaternion_sign",
    "lost_and_recovered",
    "wrong_relocalization",
    "reference_gap",
    "timestamp_shift",
    "clock_switch",
    "frame_switch",
    "no_estimate",
)
SYNTHETIC_LIMITS = Limits(
    ate_rmse_m=0.05,
    ate_max_m=0.10,
    ate_rmse_deg=3.0,
    rpe_rmse_m=0.025,
    rpe_rmse_deg=2.0,
    min_pose_coverage=1.0,
    min_pair_coverage=1.0,
    max_pair_gap_ms=1000,
)


def _path(kind: Paths, index: int) -> tuple[Vector, Quaternion]:
    if kind == "straight":
        return (index * 0.2, 0.0, 0.0), _yaw(0)
    if kind == "in_place_turn":
        return (0.0, 0.0, 0.0), _yaw(index * 18)
    side, along = min(index // 5, 3), index - min(index // 5, 3) * 5
    corners = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    directions = ((1, 0), (0, 1), (-1, 0), (0, -1))
    x, y = corners[side]
    dx, dy = directions[side]
    return (x + dx * along / 5, y + dy * along / 5, 0.0), _yaw(side * 90)


def _sample_digest(samples: tuple[Pose, ...], source: str) -> str:
    payload = json.dumps(
        [source, [sample.model_dump(mode="json") for sample in samples]], sort_keys=True
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def _synthetic_pair(kind: Paths, scenario: str) -> EvaluationInput:
    reference, estimate = [], []
    for index in range(21):
        position, rotation = _path(kind, index)
        stamp = index * 500
        if scenario == "reference_gap" and index >= 10:
            stamp += 2000
        pose = Pose(
            sample_id=f"sample-{index}",
            timestamp_ms=stamp,
            position_m=position,
            rotation_xyzw=rotation,
        )
        reference.append(pose)
        x, y, z = position
        if scenario in {"small_drift", "large_drift"}:
            x += index * (0.001 if scenario == "small_drift" else 0.03)
        elif scenario == "translation_offset":
            x += 0.5
        elif scenario == "rotation_offset":
            rotation = _quat_mul(_yaw(18), rotation)
        elif scenario == "scale_error":
            x, y, z = x * 1.2, y * 1.2, z * 1.2
        elif scenario == "quaternion_sign":
            a, b, c, d = rotation
            rotation = -a, -b, -c, -d
        elif scenario == "wrong_relocalization" and index >= 12:
            y += 0.4
        elif scenario == "no_estimate" or (
            scenario == "lost_and_recovered" and 7 <= index < 12
        ):
            continue
        elif scenario == "timestamp_shift":
            stamp += 1
        estimate.append(
            Pose(
                sample_id=pose.sample_id,
                timestamp_ms=stamp,
                position_m=(x, y, z),
                rotation_xyzw=rotation,
            )
        )
    truth = tuple(reference)
    found = tuple(estimate)
    return EvaluationInput(
        reference=Trajectory(
            session_id=kind,
            frame_id="synthetic-world",
            clock_id="synthetic-clock",
            source_id="synthetic-reference",
            evidence_sha256=_sample_digest(truth, "reference"),
            unit="m",
            handedness="right",
            pose_convention="body_to_frame",
            samples=truth,
        ),
        estimate=Trajectory(
            session_id=kind,
            frame_id="other-frame" if scenario == "frame_switch" else "synthetic-world",
            clock_id="other-clock" if scenario == "clock_switch" else "synthetic-clock",
            source_id="synthetic-estimate",
            evidence_sha256=_sample_digest(found, "estimate"),
            unit="m",
            handedness="right",
            pose_convention="body_to_frame",
            samples=found,
        ),
        limits=SYNTHETIC_LIMITS,
    )


def benchmark() -> dict[str, object]:
    rows = [
        {
            "path": kind,
            "scenario": scenario,
            "result": evaluate(_synthetic_pair(kind, scenario)).model_dump(mode="json"),
        }
        for kind in PATHS
        for scenario in SCENARIOS
    ]
    return {"schema_version": 1, "split": "synthetic_dev", "rows": rows}


def main(args: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Explicit evaluation input JSON")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--root", type=Path, help="Trusted local report and input root")
    options = parser.parse_args(args)
    report: dict[str, object]
    if options.input is None:
        report = benchmark()
    else:
        raw = limited(options.input, 4 * 1024**2, options.root)
        report = evaluate(EvaluationInput.model_validate_json(raw)).model_dump(
            mode="json"
        )
    write_new_report(
        options.output,
        json.dumps(report, indent=2, allow_nan=False) + "\n",
        options.root,
    )


if __name__ == "__main__":
    main()
