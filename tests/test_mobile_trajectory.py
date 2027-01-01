import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from venom_module_cooperation_lab.perception.mobile_trajectory import (
    PATHS,
    SCENARIOS,
    EvaluationInput,
    Pose,
    Trajectory,
    _synthetic_pair,
    benchmark,
    evaluate,
    main,
)


@pytest.mark.parametrize("kind", PATHS)
@pytest.mark.parametrize("scenario", ["exact", "quaternion_sign", "small_drift"])
def test_exact_and_bounded_drift(kind, scenario):
    result = evaluate(_synthetic_pair(kind, scenario))
    assert result.status == "thresholds_met"
    assert result.qualification_available is False
    assert result.pose_coverage == result.pair_coverage == 1
    assert result.ate_translation_m.count == 21
    assert result.rpe_translation_m.count == 20
    if scenario != "small_drift":
        assert result.ate_rotation_deg.rmse == pytest.approx(0, abs=1e-12)
        assert result.rpe_rotation_deg.rmse == pytest.approx(0, abs=1e-12)
        assert result.ate_translation_m.rmse == pytest.approx(0)
        assert result.rpe_translation_m.rmse == pytest.approx(0)
    else:
        assert result.ate_translation_m.maximum == pytest.approx(0.02)
        assert result.rpe_translation_m.rmse == pytest.approx(0.001)


def test_world_transform_and_scale_remain_visible():
    shifted = evaluate(_synthetic_pair("straight", "translation_offset"))
    assert shifted.status == "rejected"
    assert shifted.ate_translation_m.rmse == pytest.approx(0.5)
    assert shifted.rpe_translation_m.rmse == pytest.approx(0, abs=1e-12)
    assert shifted.alignment == "none"
    rotated = evaluate(_synthetic_pair("square_loop", "rotation_offset"))
    assert rotated.ate_rotation_deg.rmse == pytest.approx(18)
    assert rotated.rpe_rotation_deg.rmse == pytest.approx(0, abs=1e-12)
    assert rotated.rpe_translation_m.rmse == pytest.approx(0.4 * 0.15643446504)
    assert set(rotated.reasons) == {
        "ate_rotation_rmse_exceeded",
        "rpe_translation_rmse_exceeded",
    }
    scaled = evaluate(_synthetic_pair("straight", "scale_error"))
    assert scaled.ate_translation_m.maximum == pytest.approx(0.8)
    assert scaled.rpe_translation_m.rmse == pytest.approx(0.04)
    assert scaled.status == "rejected"
    stationary = evaluate(_synthetic_pair("in_place_turn", "scale_error"))
    assert stationary.status == "thresholds_met"


def test_loss_and_recovery_never_bridge_missing_poses():
    lost = evaluate(_synthetic_pair("square_loop", "lost_and_recovered"))
    assert lost.status == "rejected"
    assert lost.matched_count == lost.estimate_count == 16
    assert lost.pose_coverage == pytest.approx(16 / 21)
    assert lost.matched_pair_count == 14
    assert lost.pair_coverage == pytest.approx(14 / 20)
    assert set(lost.reasons) == {
        "incomplete_pose_coverage",
        "incomplete_pair_coverage",
        "pose_coverage_below_limit",
        "pair_coverage_below_limit",
    }
    assert lost.ate_translation_m.rmse == lost.rpe_translation_m.rmse == 0
    relocalized = evaluate(_synthetic_pair("straight", "wrong_relocalization"))
    assert relocalized.status == "rejected"
    assert relocalized.rpe_translation_m.maximum == pytest.approx(0.4)
    assert relocalized.rpe_translation_m.rmse == pytest.approx(0.4 / 20**0.5)


def test_reference_gap_is_counted_in_pair_denominator():
    gap = evaluate(_synthetic_pair("straight", "reference_gap"))
    assert gap.pose_coverage == 1
    assert gap.reference_gap_count == 1
    assert gap.reference_pair_count == 20
    assert gap.matched_pair_count == 19
    assert gap.pair_coverage == 0.95
    assert set(gap.reasons) == {
        "reference_time_gap",
        "incomplete_pair_coverage",
        "pair_coverage_below_limit",
    }


@pytest.mark.parametrize(
    ("scenario", "reason"),
    [
        ("clock_switch", "clock_mismatch"),
        ("frame_switch", "frame_mismatch"),
        ("timestamp_shift", "timestamp_mismatch"),
        ("no_estimate", "pose_coverage_below_limit"),
    ],
)
def test_missing_associations_fail_closed(scenario, reason):
    result = evaluate(_synthetic_pair("straight", scenario))
    assert result.status == "rejected"
    assert result.matched_count == result.matched_pair_count == 0
    assert result.ate_translation_m is result.rpe_rotation_deg is None
    assert {reason, "no_associated_poses", "no_associated_pairs"} <= set(result.reasons)
    assert result.timestamp_mismatch_count == (
        21 if scenario == "timestamp_shift" else 0
    )


def test_provenance_and_unexpected_samples():
    request = _synthetic_pair("straight", "exact")
    unrelated = request.estimate.model_copy(
        update={"session_id": "different", "source_id": request.reference.source_id}
    )
    result = evaluate(request.model_copy(update={"estimate": unrelated}))
    assert result.matched_count == 0
    assert "session_mismatch" in result.reasons
    assert "independent_evidence_missing" in result.reasons
    assert result.reference.sha256 == request.reference.evidence_sha256
    assert result.estimate.session_id == "different"
    samples = request.estimate.samples
    samples = (
        *samples,
        samples[-1].model_copy(update={"sample_id": "extra", "timestamp_ms": 10500}),
    )
    extra = request.estimate.model_copy(update={"samples": samples})
    result = evaluate(request.model_copy(update={"estimate": extra}))
    assert result.matched_count == 21
    assert result.unmatched_estimate_count == 1
    assert result.status == "rejected"
    assert result.reasons == ("unexpected_estimate_samples",)


def test_relative_rotation_limit_and_explicit_coverage_profile():
    request = _synthetic_pair("in_place_turn", "exact")
    samples = tuple(
        pose.model_copy(update={"rotation_xyzw": (0.0, 0.0, 0.0, 1.0)})
        for pose in request.estimate.samples
    )
    result = evaluate(
        request.model_copy(
            update={
                "estimate": request.estimate.model_copy(update={"samples": samples})
            }
        )
    )
    assert result.rpe_rotation_deg.rmse == pytest.approx(18)
    assert "rpe_rotation_rmse_exceeded" in result.reasons
    partial = _synthetic_pair("straight", "lost_and_recovered")
    relaxed = partial.limits.model_copy(
        update={"min_pose_coverage": 0.5, "min_pair_coverage": 0.5}
    )
    result = evaluate(partial.model_copy(update={"limits": relaxed}))
    assert result.status == "rejected"
    assert result.reasons == ("incomplete_pose_coverage", "incomplete_pair_coverage")
    assert not result.qualification_available


def test_relative_translation_uses_full_start_body_rotation():
    request = _synthetic_pair("straight", "exact")
    half_angle = 2**-0.5
    body_x = (half_angle, 0.0, 0.0, half_angle)
    body_y = (0.0, half_angle, 0.0, half_angle)

    def rotated_path(trajectory, quaternion):
        poses = tuple(
            pose.model_copy(
                update={
                    "position_m": (0.0, float(index), 0.0),
                    "rotation_xyzw": quaternion,
                }
            )
            for index, pose in enumerate(trajectory.samples)
        )
        return trajectory.model_copy(update={"samples": poses})

    result = evaluate(
        request.model_copy(
            update={
                "reference": rotated_path(request.reference, body_x),
                "estimate": rotated_path(request.estimate, body_y),
            }
        )
    )
    assert result.ate_translation_m.rmse == 0
    assert result.ate_rotation_deg.rmse == pytest.approx(120)
    assert result.rpe_translation_m.rmse == pytest.approx(2**0.5)
    assert result.rpe_rotation_deg.rmse == pytest.approx(0, abs=1e-12)


def test_input_validation():
    request = _synthetic_pair("straight", "exact")
    pose = request.reference.samples[0]
    with pytest.raises(ValidationError, match="unit_quaternion_required"):
        Pose.model_validate(
            {**pose.model_dump(), "rotation_xyzw": (0.0, 0.0, 0.0, 0.1)}
        )
    with pytest.raises(ValidationError):
        Pose.model_validate(
            {**pose.model_dump(), "position_m": (float("nan"), 0.0, 0.0)}
        )
    with pytest.raises(ValidationError, match="duplicate_sample_id"):
        Trajectory.model_validate(
            {**request.reference.model_dump(), "samples": (pose, pose)}
        )
    with pytest.raises(ValidationError, match="nonmonotonic_sample_time"):
        Trajectory.model_validate(
            {
                **request.reference.model_dump(),
                "samples": tuple(reversed(request.reference.samples)),
            }
        )
    with pytest.raises(ValidationError):
        Trajectory.model_validate({**request.reference.model_dump(), "unit": "cm"})
    without_units = request.reference.model_dump()
    without_units.pop("unit")
    with pytest.raises(ValidationError, match="unit"):
        Trajectory.model_validate(without_units)
    with pytest.raises(ValidationError, match="at_least_two_reference_poses_required"):
        EvaluationInput.model_validate(
            {
                **request.model_dump(),
                "reference": request.reference.model_copy(update={"samples": (pose,)}),
            }
        )


def test_deterministic_benchmark_and_cli(tmp_path: Path):
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    main(["--root", str(tmp_path), "--output", str(first)])
    main(["--root", str(tmp_path), "--output", str(second)])
    assert first.read_bytes() == second.read_bytes()
    with pytest.raises(FileExistsError):
        main(["--root", str(tmp_path), "--output", str(first)])
    data = json.loads(first.read_bytes())
    assert data == benchmark()
    rows = data["rows"]
    assert len(rows) == len(PATHS) * len(SCENARIOS) == 42
    assert {row["path"] for row in rows} == set(PATHS)
    assert {row["scenario"] for row in rows} == set(SCENARIOS)
    request = _synthetic_pair("square_loop", "exact")
    input_path = tmp_path / "input.json"
    output = tmp_path / "output.json"
    input_path.write_text(request.model_dump_json())
    main(["--root", str(tmp_path), "--input", str(input_path), "--output", str(output)])
    assert json.loads(output.read_text()) == evaluate(request).model_dump(mode="json")
