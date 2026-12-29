"""Geometry evaluation must preserve independent references and abstentions."""

import hashlib
import json

import pytest

from venom_module_cooperation_lab.perception.geometry_study import (
    GeometryCase,
    GeometryManifest,
    GeometryPrediction,
    evaluate_geometry,
    main,
)

MAP_HASH = "a" * 64
CAL_HASH = "b" * 64


def manifest(**changes):
    return GeometryManifest.model_validate(
        {
            "version": 1,
            "map_id": "map",
            "map_revision": "r1",
            "map_sha256": MAP_HASH,
            "truth_sha256": "c" * 64,
            "frame_id": "world",
            "unit": "m",
            "axes": ("x", "y", "z"),
            "handedness": "right",
            "origin": "fixture",
            "sessions": (
                {"session_id": "fit-and-check", "partition": "dev"},
                {"session_id": "independent", "partition": "test"},
            ),
            "calibration_sha256": {"cal1": CAL_HASH},
            "max_pose_delta_ms": 10.0,
        }
        | changes
    )


def case(case_id, **changes):
    return GeometryCase.model_validate(
        {
            "version": 1,
            "session_id": "independent",
            "case_id": case_id,
            "source_id": "camera",
            "calibration_id": "cal1",
            "frame_id": "world",
            "purpose": "check",
            "label_source": "manual",
            "reference_position_m": (1.0, 0.0, 0.0),
            "reference_zone": "room",
            "reference_relation": "on",
        }
        | changes
    )


def prediction(case_id, **changes):
    return GeometryPrediction.model_validate(
        {
            "version": 1,
            "session_id": "independent",
            "case_id": case_id,
            "source_id": "camera",
            "calibration_id": "cal1",
            "calibration_sha256": CAL_HASH,
            "frame_id": "world",
            "map_revision": "r1",
            "map_sha256": MAP_HASH,
            "status": "qualified",
            "origin": "fixture",
            "capture_clock_id": "monotonic",
            "pose_clock_id": "monotonic",
            "capture_ms": 100.0,
            "pose_ms": 102.0,
            "position_m": (0.0, 0.0, 0.0),
            "position_error_bound_m": 1.5,
            "zone": "room",
            "relation": "on",
            "elapsed_ms": 5.0,
        }
        | changes
    )


def test_accuracy_coverage_and_independent_only():
    rows = [
        case("fit", purpose="fit"),
        case("check"),
        case("missing"),
        case(
            "ambiguous",
            reference_position_m=None,
            reference_zone=None,
            reference_relation=None,
        ),
        case("wrong"),
    ]
    outputs = [
        prediction("fit", position_m=(1000.0, 0.0, 0.0)),
        prediction("check"),
        prediction(
            "missing",
            status="unavailable",
            pose_ms=None,
            position_m=None,
            position_error_bound_m=None,
            zone=None,
            relation=None,
        ),
        prediction("ambiguous"),
        prediction("wrong", position_m=(3.0, 0.0, 0.0), zone="other", relation="near"),
    ]
    report = evaluate_geometry(manifest(), rows, outputs, "test")
    assert report["origin"] == "fixture"
    assert report["fit_cases_excluded"] == 1
    summary = report["independent"]
    assert summary["cases"] == 4
    assert summary["coverage"] == 0.75
    assert summary["position_coverage"] == pytest.approx(2 / 3)
    assert summary["position_mean_error_m"] == 1.5
    assert summary["position_median_error_m"] == 1.5
    assert summary["position_p95_error_m"] == summary["position_max_error_m"] == 2.0
    assert summary["position_unverified_assertions"] == 1
    assert summary["position_bound_violations"] == 1
    assert summary["position_bound_coverage"] == 0.5
    for category in ("zone", "relation"):
        assert summary[category] == {
            "known": 3,
            "correct": 1,
            "wrong": 1,
            "withheld": 1,
            "unverified_assertions": 1,
            "accuracy_on_assertions": 0.5,
            "coverage_on_known": pytest.approx(2 / 3),
        }
    assert report["by_source"] == {"camera": summary}
    assert report["by_source_calibrations"] == {
        "camera": [next(iter(manifest().calibration_sha256.values()))]
    }
    assert report["by_session"] == {"independent": summary}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"map_revision": "other"}, "map or reference"),
        ({"map_sha256": "c" * 64}, "map or reference"),
        ({"frame_id": "other"}, "map or reference"),
        ({"calibration_sha256": "c" * 64}, "source or calibration"),
        ({"source_id": "other"}, "source or calibration"),
        ({"calibration_id": "other"}, "source or calibration"),
        ({"pose_ms": None}, "stale or missing"),
        ({"pose_clock_id": "different"}, "stale or missing"),
        ({"pose_ms": 111.0}, "stale or missing"),
        ({"status": "unavailable"}, "contains an assertion"),
        ({"origin": "measured"}, "differs from study origin"),
        ({"position_error_bound_m": None}, "provided together"),
        (
            {
                "zone": None,
                "relation": None,
                "position_m": None,
                "position_error_bound_m": None,
            },
            "no assertion",
        ),
    ],
)
def test_invalid_predictions(changes, message):
    with pytest.raises(ValueError, match=message):
        evaluate_geometry(manifest(), [case("1")], [prediction("1", **changes)], "test")


def test_reject_duplicate_missing_wrong_partition_and_fit_only():
    row = case("1")
    result = prediction("1")
    with pytest.raises(ValueError, match="duplicate case"):
        evaluate_geometry(manifest(), [row, row], [result], "test")
    with pytest.raises(ValueError, match="duplicate case"):
        evaluate_geometry(manifest(), [row], [result, result], "test")
    with pytest.raises(ValueError, match="coverage differs"):
        evaluate_geometry(manifest(), [row], [], "test")
    with pytest.raises(ValueError, match="chosen partition"):
        evaluate_geometry(manifest(), [row], [result], "dev")
    with pytest.raises(ValueError, match="independent control"):
        evaluate_geometry(manifest(), [case("1", purpose="fit")], [result], "test")
    with pytest.raises(ValueError, match="mixed-partition"):
        duplicate = manifest(sessions=(manifest().sessions[0],) * 2)
        evaluate_geometry(duplicate, [row], [result], "test")


def test_no_measurements_reports_null_not_accuracy():
    result = prediction(
        "1",
        status="unavailable",
        pose_ms=None,
        position_m=None,
        position_error_bound_m=None,
        zone=None,
        relation=None,
    )
    report = evaluate_geometry(
        manifest(),
        [
            case(
                "1",
                reference_position_m=None,
                reference_zone=None,
                reference_relation=None,
            )
        ],
        [result],
        "test",
    )["independent"]
    assert report["coverage"] == 0
    assert report["position_coverage"] is None
    assert report["position_mean_error_m"] is None
    assert report["position_bound_coverage"] is None
    assert report["position_p95_error_m"] is None
    assert report["zone"]["accuracy_on_assertions"] is None


def test_cli_read_and_private_output(tmp_path, capsys, monkeypatch):
    scope = tmp_path / "manifest.json"
    truth = tmp_path / "truth.jsonl"
    results = tmp_path / "predictions.jsonl"
    output = tmp_path / "report.json"
    map_path = tmp_path / "map.json"
    calibration = tmp_path / "calibration.json"
    map_document = {
        "schema_version": 1,
        "map_id": "map",
        "revision": "r1",
        "status": "validated",
        "frame": {
            "id": "world",
            "unit": "m",
            "axes": ["right", "forward", "up"],
            "handedness": "right",
        },
        "layers": [{"status": "validated", "frame_id": "world"}],
    }
    map_path.write_text(json.dumps(map_document, sort_keys=True, separators=(",", ":")))
    calibration.write_text("{}")
    truth.write_text(case("1").model_dump_json() + "\n")
    map_sha = hashlib.sha256(map_path.read_bytes()).hexdigest()
    calibration_sha = hashlib.sha256(calibration.read_bytes()).hexdigest()
    scope.write_text(
        manifest(
            map_sha256=map_sha,
            axes=("right", "forward", "up"),
            truth_sha256=hashlib.sha256(truth.read_bytes()).hexdigest(),
            calibration_sha256={"cal1": calibration_sha},
        ).model_dump_json()
    )
    results.write_text(
        prediction(
            "1",
            map_sha256=map_sha,
            calibration_sha256=calibration_sha,
        ).model_dump_json()
        + "\n"
    )
    args = [
        "--root",
        str(tmp_path),
        "--manifest",
        str(scope),
        "--map",
        str(map_path),
        "--calibration",
        "cal1",
        str(calibration),
        "--truth",
        str(truth),
        "--predictions",
        str(results),
        "--partition",
        "test",
    ]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["independent"]["cases"] == 1

    original_truth = truth.read_bytes()
    original_scope = scope.read_bytes()
    original_results = results.read_bytes()
    unicode_case = "room\u2028one"
    truth.write_bytes(case(unicode_case).model_dump_json().encode("utf-8") + b"\r\n")
    scope.write_text(
        GeometryManifest.model_validate_json(original_scope)
        .model_copy(
            update={"truth_sha256": hashlib.sha256(truth.read_bytes()).hexdigest()}
        )
        .model_dump_json()
    )
    results.write_bytes(
        prediction(unicode_case, map_sha256=map_sha, calibration_sha256=calibration_sha)
        .model_dump_json()
        .encode("utf-8")
        + b"\r\n"
    )
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["independent"]["cases"] == 1
    truth.write_bytes(original_truth)
    scope.write_bytes(original_scope)
    results.write_bytes(original_results)
    assert main(args + ["--output", str(output)]) == 0
    assert json.loads(output.read_text())["independent"]["cases"] == 1
    assert main(args + ["--output", str(output)]) == 2
    assert capsys.readouterr().err
    truth.write_text(truth.read_text() + "\n")
    assert main(args) == 2
    assert "digest mismatch" in capsys.readouterr().err
    truth.write_text(case("1").model_dump_json() + "\n")
    assert main(args + ["--calibration", "cal1", str(calibration)]) == 2
    assert "artifact set differs" in capsys.readouterr().err
    calibration.write_text("changed")
    assert main(args) == 2
    assert "digest mismatch" in capsys.readouterr().err
    calibration.write_text("{}")
    original = manifest(
        map_sha256=map_sha,
        truth_sha256=hashlib.sha256(truth.read_bytes()).hexdigest(),
        calibration_sha256={"cal1": calibration_sha},
    ).model_dump()
    map_path.write_text("[]")
    original["map_sha256"] = hashlib.sha256(map_path.read_bytes()).hexdigest()
    scope.write_text(json.dumps(original))
    assert main(args) == 2
    assert "invalid map document" in capsys.readouterr().err
    map_path.write_text("{}")
    original["map_sha256"] = hashlib.sha256(map_path.read_bytes()).hexdigest()
    scope.write_text(json.dumps(original))
    assert main(args) == 2
    assert "disagrees" in capsys.readouterr().err

    original["axes"] = ["right", "forward", "up"]
    for document, compact, error in (
        (map_document | {"schema_version": True}, True, "disagrees"),
        (map_document | {"layers": []}, True, "lacks qualified reference layers"),
        (
            map_document | {"layers": [{"status": "pending", "frame_id": "world"}]},
            True,
            "lacks qualified reference layers",
        ),
        (map_document, False, "is not canonical"),
    ):
        map_path.write_text(
            json.dumps(
                document, sort_keys=True, separators=(",", ":") if compact else None
            )
        )
        original["map_sha256"] = hashlib.sha256(map_path.read_bytes()).hexdigest()
        scope.write_text(json.dumps(original))
        assert main(args) == 2
        assert error in capsys.readouterr().err

    for malformed in ('["' + "PRIVATE_MAP_DATA" + '"]', "[" * 2000 + "0" + "]" * 2000):
        scope.write_text(malformed)
        assert main(args) == 2
        assert capsys.readouterr().err == "invalid geometry evidence\n"

    map_path.write_text("[" * 2000 + "0" + "]" * 2000)
    original["map_sha256"] = hashlib.sha256(map_path.read_bytes()).hexdigest()
    scope.write_text(json.dumps(original))
    assert main(args) == 2
    assert capsys.readouterr().err in {
        "invalid geometry evidence\n",
        "invalid map document\n",
    }

    def exceed_recursion_limit(*args, **kwargs):
        raise RecursionError

    with monkeypatch.context() as context:
        context.setattr(json, "loads", exceed_recursion_limit)
        assert main(args) == 2
    assert capsys.readouterr().err == "invalid geometry evidence\n"
