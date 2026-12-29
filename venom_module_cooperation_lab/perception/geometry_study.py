"""Independent offline evaluation of qualified spatial observations."""

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from collections.abc import Sequence
from math import ceil, dist
from pathlib import Path
from statistics import mean, median
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from ..language.research_cli import limited, write_new_report
from . import V1, Id, NonNegative, Record

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Coordinate = Annotated[float, Field(ge=-1_000_000_000, le=1_000_000_000)]
Point = tuple[Coordinate, Coordinate, Coordinate]
Relation = Literal["inside", "on", "near"]
Partition = Literal["dev", "test"]
StudyOrigin = Literal["fixture", "measured"]
ReferenceAxes = (
    tuple[Literal["x"], Literal["y"], Literal["z"]]
    | tuple[Literal["right"], Literal["forward"], Literal["up"]]
)


class SpatialSession(Record):
    session_id: Id
    partition: Partition


class GeometryManifest(V1):
    """Frozen evaluation scope; the reference frame is metric XYZ, Z up."""

    map_id: Id
    map_revision: Id
    map_sha256: Digest
    truth_sha256: Digest
    frame_id: Id
    unit: Literal["m"]
    axes: ReferenceAxes
    origin: StudyOrigin
    handedness: Literal["right"]
    sessions: tuple[SpatialSession, ...] = Field(min_length=1)
    calibration_sha256: dict[Id, Digest] = Field(min_length=1)
    max_pose_delta_ms: NonNegative


class GeometryCase(V1):
    session_id: Id
    case_id: Id
    source_id: Id
    calibration_id: Id
    frame_id: Id
    purpose: Literal["fit", "check"]
    label_source: Id
    reference_position_m: Point | None
    reference_zone: Id | None
    reference_relation: Relation | None


class GeometryPrediction(V1):
    session_id: Id
    case_id: Id
    source_id: Id
    calibration_id: Id
    calibration_sha256: Digest
    frame_id: Id
    map_revision: Id
    map_sha256: Digest
    status: Literal["qualified", "unavailable"]
    origin: StudyOrigin
    capture_clock_id: Id
    pose_clock_id: Id | None
    capture_ms: NonNegative
    pose_ms: NonNegative | None
    position_m: Point | None
    position_error_bound_m: Annotated[float, Field(gt=0)] | None
    zone: Id | None
    relation: Relation | None
    elapsed_ms: NonNegative


def _index_cases[T: (GeometryCase, GeometryPrediction)](
    rows: list[T],
) -> dict[tuple[str, str], T]:
    indexed = {}
    for row in rows:
        key = (row.session_id, row.case_id)
        if key in indexed:
            raise ValueError(f"duplicate case: {key}")
        indexed[key] = row
    return indexed


def _validate_pair(
    manifest: GeometryManifest,
    case: GeometryCase,
    result: GeometryPrediction,
) -> None:
    if (
        case.frame_id != manifest.frame_id
        or result.frame_id != manifest.frame_id
        or result.map_revision != manifest.map_revision
        or result.map_sha256 != manifest.map_sha256
    ):
        raise ValueError("inconsistent map or reference frame")
    if (
        result.source_id != case.source_id
        or result.calibration_id != case.calibration_id
        or result.calibration_sha256
        != manifest.calibration_sha256.get(case.calibration_id)
    ):
        raise ValueError("inconsistent source or calibration")
    if result.origin != manifest.origin:
        raise ValueError("prediction origin differs from study origin")
    if (result.position_m is None) != (result.position_error_bound_m is None):
        raise ValueError("position and error bound must be provided together")
    has_output = any(
        item is not None for item in (result.position_m, result.zone, result.relation)
    )
    if result.status == "unavailable":
        if has_output:
            raise ValueError("unavailable prediction contains an assertion")
        return
    if not has_output:
        raise ValueError("qualified prediction has no assertion")
    if (
        result.pose_ms is None
        or result.pose_clock_id != result.capture_clock_id
        or abs(result.pose_ms - result.capture_ms) > manifest.max_pose_delta_ms
    ):
        raise ValueError("qualified prediction has stale or missing pose")


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _percentile95(values: list[float]) -> float | None:
    if not values:
        return None
    return sorted(values)[ceil(0.95 * len(values)) - 1]


def _summary(
    rows: list[tuple[GeometryCase, GeometryPrediction]],
) -> dict[str, object]:
    errors_and_bounds = [
        (
            dist(case.reference_position_m, result.position_m),
            result.position_error_bound_m,
        )
        for case, result in rows
        if case.reference_position_m is not None
        and result.position_m is not None
        and result.position_error_bound_m is not None
    ]
    errors = [error for error, _ in errors_and_bounds]
    bound_violations = sum(error > bound for error, bound in errors_and_bounds)
    qualified = sum(result.status == "qualified" for _, result in rows)
    known_position = sum(case.reference_position_m is not None for case, _ in rows)
    zone_pairs = [(case.reference_zone, result.zone) for case, result in rows]
    relation_pairs = [
        (case.reference_relation, result.relation) for case, result in rows
    ]
    return {
        "cases": len(rows),
        "qualified": qualified,
        "coverage": _rate(qualified, len(rows)),
        "position_reference_count": known_position,
        "position_measured_count": len(errors),
        "position_coverage": _rate(len(errors), known_position),
        "position_mean_error_m": mean(errors) if errors else None,
        "position_median_error_m": median(errors) if errors else None,
        "position_p95_error_m": _percentile95(errors),
        "position_max_error_m": max(errors) if errors else None,
        "position_bound_violations": bound_violations,
        "position_bound_coverage": _rate(len(errors) - bound_violations, len(errors)),
        "position_unverified_assertions": sum(
            case.reference_position_m is None and result.position_m is not None
            for case, result in rows
        ),
        "zone": _categorical(zone_pairs),
        "relation": _categorical(relation_pairs),
        "elapsed_p95_ms": _percentile95([result.elapsed_ms for _, result in rows]),
    }


def _categorical(pairs: Sequence[tuple[str | None, str | None]]) -> dict[str, object]:
    known = sum(truth is not None for truth, _ in pairs)
    correct = sum(truth is not None and value == truth for truth, value in pairs)
    wrong = sum(
        truth is not None and value is not None and value != truth
        for truth, value in pairs
    )
    unverified = sum(truth is None and value is not None for truth, value in pairs)
    return {
        "known": known,
        "correct": correct,
        "wrong": wrong,
        "withheld": known - correct - wrong,
        "unverified_assertions": unverified,
        "accuracy_on_assertions": _rate(correct, correct + wrong),
        "coverage_on_known": _rate(correct + wrong, known),
    }


def evaluate_geometry(
    manifest: GeometryManifest,
    truth: list[GeometryCase],
    predictions: list[GeometryPrediction],
    partition: Partition,
) -> dict[str, object]:
    sessions = {session.session_id: session.partition for session in manifest.sessions}
    if len(sessions) != len(manifest.sessions):
        raise ValueError("duplicate or mixed-partition session")
    expected = _index_cases(truth)
    actual = _index_cases(predictions)
    if expected.keys() != actual.keys():
        raise ValueError("prediction coverage differs from reference manifest")
    by_source: dict[str, list[tuple[GeometryCase, GeometryPrediction]]] = defaultdict(
        list
    )
    by_session: dict[str, list[tuple[GeometryCase, GeometryPrediction]]] = defaultdict(
        list
    )
    checks = []
    fit_count = 0
    for key, case in expected.items():
        if sessions.get(case.session_id) != partition:
            raise ValueError("case is outside the chosen partition")
        result = actual[key]
        _validate_pair(manifest, case, result)
        if case.purpose == "fit":
            fit_count += 1
            continue
        row = (case, result)
        checks.append(row)
        by_source[case.source_id].append(row)
        by_session[case.session_id].append(row)
    if not checks:
        raise ValueError("independent control cases required")
    return {
        "version": 1,
        "map_id": manifest.map_id,
        "map_revision": manifest.map_revision,
        "map_sha256": manifest.map_sha256,
        "truth_sha256": manifest.truth_sha256,
        "partition": partition,
        "origin": manifest.origin,
        "fit_cases_excluded": fit_count,
        "independent": _summary(checks),
        "by_source": {key: _summary(rows) for key, rows in sorted(by_source.items())},
        "by_source_calibrations": {
            key: sorted({result.calibration_sha256 for _, result in rows})
            for key, rows in sorted(by_source.items())
        },
        "by_session": {key: _summary(rows) for key, rows in sorted(by_session.items())},
    }


def _load_rows[T: V1](data: bytes, model: type[T]) -> list[T]:
    return [
        model.model_validate_json(line) for line in data.split(b"\n") if line.strip()
    ]


def _verify_digest(data: bytes, expected: str) -> None:
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("evidence digest mismatch")


def _source_artifacts(
    manifest: GeometryManifest,
    map_path: Path,
    calibration_paths: list[list[str]],
    root: Path | None,
) -> None:
    data = limited(map_path, 32 * 1024**2, root)
    _verify_digest(data, manifest.map_sha256)
    document = json.loads(data)
    if not isinstance(document, dict):
        raise ValueError("invalid map document")
    frame = document.get("frame")
    if (
        type(document.get("schema_version")) is not int
        or document["schema_version"] != 1
        or document.get("map_id") != manifest.map_id
        or document.get("revision") != manifest.map_revision
        or document.get("status") != "validated"
        or not isinstance(frame, dict)
        or frame.get("id") != manifest.frame_id
        or frame.get("unit") != manifest.unit
        or frame.get("axes") != list(manifest.axes)
        or frame.get("handedness") != manifest.handedness
    ):
        raise ValueError("map document disagrees with qualified reference frame")
    layers = document.get("layers")
    if (
        not isinstance(layers, list)
        or not layers
        or any(
            not isinstance(layer, dict)
            or layer.get("status") != "validated"
            or layer.get("frame_id") != manifest.frame_id
            for layer in layers
        )
    ):
        raise ValueError("map document lacks qualified reference layers")
    canonical = json.dumps(
        document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    if canonical != data:
        raise ValueError("map document is not canonical")
    paths = dict(calibration_paths)
    if (
        len(paths) != len(calibration_paths)
        or paths.keys() != manifest.calibration_sha256.keys()
    ):
        raise ValueError("calibration artifact set differs from manifest")
    for identifier, path in paths.items():
        _verify_digest(
            limited(Path(path), 8 * 1024**2, root),
            manifest.calibration_sha256[identifier],
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--map", type=Path, required=True)
    parser.add_argument("--calibration", nargs=2, action="append", required=True)
    parser.add_argument("--truth", type=Path, required=True)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--partition", choices=("dev", "test"), required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        manifest = GeometryManifest.model_validate_json(
            limited(args.manifest, 1024 * 1024, args.root)
        )
        _source_artifacts(manifest, args.map, args.calibration, args.root)
        truth_data = limited(args.truth, 64 * 1024**2, args.root)
        _verify_digest(truth_data, manifest.truth_sha256)
        report = evaluate_geometry(
            manifest,
            _load_rows(truth_data, GeometryCase),
            _load_rows(
                limited(args.predictions, 64 * 1024**2, args.root), GeometryPrediction
            ),
            args.partition,
        )
        rendered = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
        if args.output is None:
            print(rendered, end="")
        else:
            write_new_report(args.output, rendered, args.root)
    except (ValidationError, RecursionError, UnicodeError):
        print("invalid geometry evidence", file=sys.stderr)
        return 2
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
