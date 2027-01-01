"""M09 fixture-only replay and qualification barriers."""

import hashlib
import json

import pytest
from pydantic import ValidationError

from venom_module_cooperation_lab.perception.geometry_study import SpatialSession
from venom_module_cooperation_lab.perception.map_voyager_study import (
    AssistedDecision,
    Baseline,
    Candidate,
    CatalogFreeze,
    CatalogPlacement,
    CatalogSnapshot,
    Input,
    Manifest,
    SpatialSignal,
    Truth,
    View,
    _geometry_qualified,
    _winning_variants,
    evaluate,
    main,
    replay,
)


def manifest(**changes):
    values = dict(
        version=1,
        origin="fixture",
        baseline_sha256="b" * 64,
        inputs_sha256="i" * 64,
        truth_sha256="t" * 64,
        geometry_report_sha256="f" * 64,
        sessions=(SpatialSession(session_id="test1", partition="test"),),
        qualified_maps={"room": "a" * 64},
        qualified_calibrations={"quest": "c" * 64, "usb": "d" * 64},
        qualified_sources=("quest", "usb"),
        max_age_ms=100,
        max_uncertainty_m=0.15,
        ranking_bonus=0.2,
        spatial_cost_ms=1.0,
    )
    values.update(inputs_sha256="1" * 64, truth_sha256="2" * 64)
    values.update(changes)
    return Manifest(**values)


def signal(status="compatible", **changes):
    values = dict(
        source="quest",
        map_id="room",
        map_sha256="a" * 64,
        calibration_sha256="c" * 64,
        capture_sha256="e" * 64,
        observed_ms=80.0,
        status=status,
        uncertainty_m=0.1,
        tracking="tracked",
    )
    values.update(changes)
    return SpatialSignal(**values)


def row(**changes):
    capture = changes.get("capture_sha256", "e" * 64)
    values = dict(
        version=1,
        session_id="test1",
        case_id="case1",
        modality="rgb",
        capture_sha256="e" * 64,
        decision_ms=100.0,
        deadline_ms=200.0,
        baseline_id="wrong",
        baseline_cost_ms=5.0,
        spatial_path_cost_ms=6.0,
        candidates=(
            Candidate(
                candidate_id="wrong",
                appearance_score=0.8,
                eligible=True,
                spatial=signal("conflict", capture_sha256=capture),
            ),
            Candidate(
                candidate_id="right",
                appearance_score=0.7,
                eligible=True,
                spatial=signal(capture_sha256=capture),
            ),
        ),
    )
    values.update(changes)
    return Input(**values)


def label(**changes):
    values = dict(
        version=1,
        session_id="test1",
        case_id="case1",
        modality="rgb",
        capture_sha256="e" * 64,
        physical_id="right",
        resolvable=True,
    )
    values.update(changes)
    return Truth(**values)


def baseline(item):
    return Baseline(
        version=1,
        session_id=item.session_id,
        case_id=item.case_id,
        modality=item.modality,
        capture_sha256=item.capture_sha256,
        candidate_id=item.baseline_id,
        cost_ms=item.baseline_cost_ms,
    )


def test_fixture_replay_preserves_baseline_and_cannot_pass():
    item = row()
    decisions = replay(manifest(), item)
    assert decisions["A"].candidate_id == "wrong"
    assert decisions["B"].candidate_id == decisions["C"].candidate_id == "right"
    result = evaluate(manifest(), [item], [label()], [baseline(item)], "test", True)
    assert result["variants"]["B"]["correct"] == 1
    assert result["decision"] == "BLOCKED"
    assert result["eligible_variants"] == []


@pytest.mark.parametrize(
    "changes",
    [
        {"map_sha256": "9" * 64},
        {"calibration_sha256": "9" * 64},
        {"tracking": "lost"},
        {"uncertainty_m": None},
        {"uncertainty_m": 0.3},
        {"observed_ms": 0.0},
    ],
)
def test_unqualified_evidence_falls_back(changes):
    item = row(
        decision_ms=110.0,
        candidates=(
            Candidate(
                candidate_id="wrong",
                appearance_score=0.8,
                eligible=True,
                spatial=signal("conflict", **changes),
            ),
            Candidate(
                candidate_id="right",
                appearance_score=0.7,
                eligible=True,
                spatial=signal(**changes),
            ),
        ),
    )
    decisions = replay(manifest(), item)
    assert decisions["B"].candidate_id == decisions["C"].candidate_id == "wrong"


def test_reject_future_or_other_capture_and_frozen_baseline_mismatch():
    for changes in ({"observed_ms": 101.0}, {"capture_sha256": "9" * 64}):
        candidate = Candidate(
            candidate_id="wrong",
            appearance_score=0.8,
            eligible=True,
            spatial=signal(**changes),
        )
        with pytest.raises(ValidationError, match="another or future capture"):
            row(candidates=(candidate,))
    item = row()
    frozen = baseline(item).model_copy(update={"candidate_id": "right"})
    policy, truth = manifest(), label()
    with pytest.raises(ValueError, match="frozen baseline"):
        evaluate(policy, [item], [truth], [frozen], "test", True)


def test_next_view_chosen_without_using_future_outcome():
    first = row(baseline_id=None, candidates=())
    high = View(
        source="quest",
        expected_utility=0.9,
        capture_sha256="9" * 64,
        observed_ms=150.0,
        total_cost_ms=5.0,
        candidates=(),
    )
    low = View(
        source="usb",
        expected_utility=0.5,
        capture_sha256="8" * 64,
        observed_ms=160.0,
        total_cost_ms=1.0,
        candidates=(
            Candidate(
                candidate_id="right",
                appearance_score=1.0,
                eligible=True,
                spatial=signal(
                    source="usb",
                    calibration_sha256="d" * 64,
                    capture_sha256="8" * 64,
                    observed_ms=155.0,
                ),
            ),
        ),
    )
    result = replay(manifest(), first.model_copy(update={"views": (low, high)}))["D"]
    assert result.selected_source == "quest"
    assert result.candidate_id is None
    assert result.cost_ms == 12.0


def test_wrong_association_regression_detected():
    item = row()
    truth = label(physical_id="wrong")
    result = evaluate(manifest(), [item], [truth], [baseline(item)], "test", True)
    assert result["variants"]["B"]["new_wrong"] == 1
    assert result["variants"]["B"]["lost_baseline_correct"] == 1


def test_measured_gate_requires_independent_sessions_and_all_modalities():
    sessions = tuple(
        SpatialSession(session_id=f"s{i}", partition="test") for i in range(3)
    )
    policy = manifest(origin="measured", sessions=sessions)
    rows, labels = [], []
    for session in sessions:
        for index in range(18):
            capture = hashlib.sha256(
                f"{session.session_id}/{index}".encode()
            ).hexdigest()
            for modality in ("rgb", "ir", "rgb_ir"):
                item = row(
                    session_id=session.session_id,
                    case_id=f"case{index}",
                    modality=modality,
                    capture_sha256=capture,
                )
                positive = index < 12
                if not positive:
                    item = item.model_copy(
                        update={"baseline_id": None, "candidates": ()}
                    )
                rows.append(item)
                labels.append(
                    label(
                        session_id=session.session_id,
                        case_id=item.case_id,
                        modality=modality,
                        capture_sha256=capture,
                        resolvable=positive,
                        physical_id="right" if positive else None,
                    )
                )
    result = evaluate(policy, rows, labels, list(map(baseline, rows)), "test", True)
    assert result["decision"] == "GO"  # synthetic unit case only
    assert result["independent_cases"] == {
        "positive": 36,
        "negative": 18,
        "sessions": 3,
    }
    assert (
        evaluate(policy, rows, labels, list(map(baseline, rows)), "test", False)[
            "decision"
        ]
        == "BLOCKED"
    )
    assert (
        evaluate(
            policy, rows[:-1], labels[:-1], list(map(baseline, rows[:-1])), "test", True
        )["decision"]
        == "BLOCKED"
    )


def test_cli_bound_artifacts_and_report(tmp_path, capsys):
    item = row()
    truth = label()
    frozen = baseline(item)
    inputs = item.model_dump_json().encode()
    truth_bytes = truth.model_dump_json().encode()
    baseline_bytes = frozen.model_dump_json().encode()
    geometry = json.dumps({"origin": "fixture"}).encode()

    def digest(value):
        return hashlib.sha256(value).hexdigest()

    config = manifest(
        inputs_sha256=digest(inputs),
        truth_sha256=digest(truth_bytes),
        baseline_sha256=digest(baseline_bytes),
        geometry_report_sha256=digest(geometry),
    )
    paths = {}
    for name, payload in (
        ("manifest", config.model_dump_json().encode()),
        ("inputs", inputs),
        ("truth", truth_bytes),
        ("baseline", baseline_bytes),
        ("geometry-report", geometry),
    ):
        path = tmp_path / name
        path.write_bytes(payload)
        paths[name] = path
    report = tmp_path / "report.json"
    args = ["--root", str(tmp_path), "--partition", "test", "--output", str(report)]
    for name, path in paths.items():
        args.extend(("--" + name, str(path)))
    assert main(args) == 0
    assert json.loads(report.read_bytes())["decision"] == "BLOCKED"
    assert main(args) == 2  # existing report is immutable
    paths["truth"].write_bytes(b"tampered")
    assert main(args) == 2
    paths["truth"].write_bytes(truth_bytes)
    invalid = json.loads(inputs)
    invalid["modality"] = "SYNTHETIC_PRIVATE_MARKER"
    invalid_inputs = json.dumps(invalid).encode()
    paths["inputs"].write_bytes(invalid_inputs)
    paths["manifest"].write_text(
        config.model_copy(
            update={"inputs_sha256": digest(invalid_inputs)}
        ).model_dump_json()
    )
    capsys.readouterr()
    assert main(args) == 2
    assert capsys.readouterr().err == "invalid study record\n"


def test_geometry_report_must_cover_exact_map_and_calibration_hashes():
    policy = manifest(origin="measured")
    metrics = {
        "position_p95_error_m": 0.1,
        "position_bound_coverage": 0.95,
        "position_unverified_assertions": 0,
        "zone": {
            "accuracy_on_assertions": 1.0,
            "coverage_on_known": 0.9,
            "wrong": 0,
            "unverified_assertions": 0,
        },
        "relation": {"wrong": 0, "unverified_assertions": 0},
    }
    report = {
        "origin": "measured",
        "partition": "test",
        "map_id": "room",
        "map_sha256": "a" * 64,
        "by_source": {source: metrics for source in policy.qualified_sources},
        "by_source_calibrations": {
            source: [digest] for source, digest in policy.qualified_calibrations.items()
        },
    }
    assert _geometry_qualified(policy, report)
    for key, invalid in (
        ("position_p95_error_m", -0.01),
        ("position_p95_error_m", float("nan")),
        ("position_bound_coverage", 1.01),
        ("position_bound_coverage", True),
        ("position_unverified_assertions", None),
    ):
        original = metrics[key]
        metrics[key] = invalid
        assert not _geometry_qualified(policy, report)
        metrics[key] = original
    assert not _geometry_qualified(
        policy.model_copy(
            update={"qualified_maps": {"room": "a" * 64, "other": "b" * 64}}
        ),
        report,
    )
    assert not _geometry_qualified(
        policy,
        {**report, "by_source_calibrations": {"quest": ["c" * 64], "usb": ["e" * 64]}},
    )
    report.pop("by_source_calibrations")
    assert not _geometry_qualified(policy, report)


def test_rgbd_source_preserves_calibration_and_requires_ir_ablation():
    policy = manifest(
        qualified_sources=("quest", "rgbd"),
        qualified_calibrations={"quest": "c" * 64, "rgbd": "d" * 64},
    )
    item = row(
        source="rgbd",
        candidates=(
            Candidate(
                candidate_id="wrong",
                appearance_score=0.8,
                eligible=True,
                spatial=signal("conflict", source="rgbd", calibration_sha256="d" * 64),
            ),
            Candidate(
                candidate_id="right",
                appearance_score=0.7,
                eligible=True,
                spatial=signal(source="rgbd", calibration_sha256="d" * 64),
            ),
        ),
    )
    assert replay(policy, item)["B"].candidate_id == "right"
    report = evaluate(policy, [item], [label()], [baseline(item)], "test", False)
    assert report["decision"] == "BLOCKED"
    assert report["blockers"] == [
        "measured_test_required",
        "insufficient_independent_situations",
        "spatial_source_qualification_required",
        "incomplete_modality_ablation",
    ]
    assert set(report["by_source"]) == {"rgbd"}
    assert set(report["by_modality"]) == {"rgb"}

    # USB is a different sensor even if the calibration digest happens to agree.
    wrong_sensor = manifest(
        qualified_sources=("quest", "usb"),
        qualified_calibrations={"quest": "c" * 64, "usb": "d" * 64},
    )
    wrong_calibration = manifest(
        qualified_sources=("quest", "rgbd"),
        qualified_calibrations={"quest": "c" * 64, "rgbd": "9" * 64},
    )
    assert replay(wrong_sensor, item)["B"].candidate_id == "wrong"
    assert replay(wrong_calibration, item)["B"].candidate_id == "wrong"
    with pytest.raises(ValidationError):
        signal(source="unknown")


def test_capture_cannot_count_across_partitions_or_cases():
    policy = manifest(
        sessions=(
            SpatialSession(session_id="test1", partition="test"),
            SpatialSession(session_id="dev1", partition="dev"),
        )
    )
    items = [row(), row(session_id="dev1")]
    labels = [label(), label(session_id="dev1")]
    frozen = [baseline(item) for item in items]
    with pytest.raises(ValueError, match="capture reused across independent cases"):
        evaluate(policy, items, labels, frozen, "test", True)


def test_next_view_requires_evidence_from_selected_sensor():
    view = View(
        source="usb",
        expected_utility=1.0,
        capture_sha256="9" * 64,
        observed_ms=150.0,
        total_cost_ms=1.0,
        candidates=(
            Candidate(
                candidate_id="right",
                appearance_score=1.0,
                eligible=True,
                spatial=signal(capture_sha256="9" * 64, observed_ms=145.0),
            ),
        ),
    )
    with pytest.raises(ValidationError, match="another sensor"):
        row(views=(view,))


@pytest.mark.parametrize(
    ("positive", "candidate_correct", "candidate_cost", "expected"),
    [
        (20, 12, 810, ["B"]),
        (21, 12, 810, []),
        (20, 11, 648, ["B"]),
        (20, 11, 648.0000000000001, []),
        (20, 11, 0, ["B"]),
    ],
)
def test_winner_thresholds(positive, candidate_correct, candidate_cost, expected):
    base = {
        "correct": 11,
        "total_cost_ms": 810,
        "new_wrong": 0,
        "lost_baseline_correct": 0,
    }
    candidate = {**base, "correct": candidate_correct, "total_cost_ms": candidate_cost}
    assert (
        _winning_variants({"A": base, "B": candidate, "C": base, "D": base}, positive)
        == expected
    )


def catalog_manifest():
    return manifest(
        catalog=CatalogFreeze(
            snapshot_sha256="1" * 64,
            mapping_version="v1",
            policy_sha256="2" * 64,
            max_placement_age_ms=100,
        )
    )


def catalog_candidate(
    candidate_id="right",
    mobility="fixed",
    recorded_ms=50,
    status="compatible",
    placement_hash="5" * 64,
):
    return Candidate(
        candidate_id=candidate_id,
        appearance_score=0.8,
        eligible=True,
        catalog=CatalogPlacement(
            candidate_id=candidate_id,
            category_id="chair",
            object_revision=1,
            placement_sha256="5" * 64,
            mobility=mobility,
            recorded_ms=recorded_ms,
        ),
        spatial=signal(status, placement_sha256=placement_hash),
    )


def test_catalog_bound_replay_keeps_assistance_separate():
    good = catalog_candidate()
    item = row(
        source="quest",
        observed_category_id="chair",
        baseline_id=None,
        candidates=(good,),
        manual_link=AssistedDecision(candidate_id="wrong", observed_ms=150, cost_ms=10),
        oracle=AssistedDecision(candidate_id="right", observed_ms=150, cost_ms=0),
    )
    snapshot = CatalogSnapshot(
        version=1, mapping_version="v1", placements=(good.catalog,)
    )
    result = evaluate(
        catalog_manifest(), [item], [label()], [baseline(item)], "test", True, snapshot
    )
    for assistance in (
        {"manual_link": None, "oracle": None},
        {
            "manual_link": AssistedDecision(
                candidate_id="right", observed_ms=150, cost_ms=10
            ),
            "oracle": AssistedDecision(
                candidate_id="wrong", observed_ms=150, cost_ms=0
            ),
        },
    ):
        changed = item.model_copy(update=assistance)
        comparison = evaluate(
            catalog_manifest(),
            [changed],
            [label()],
            [baseline(changed)],
            "test",
            True,
            snapshot,
        )
        assert comparison["variants"] == result["variants"]
        assert comparison["eligible_variants"] == result["eligible_variants"]
        assert comparison["assisted_comparisons"] != result["assisted_comparisons"]
    assert result["variants"]["B"]["correct"] == 1
    assert result["assisted_comparisons"]["manual_link"]["wrong"] == 1
    assert result["assisted_comparisons"]["oracle"]["correct"] == 1
    assert result["assisted_comparisons"]["catalog_only"]["correct"] == 1
    assert result["by_source"]["quest"]["B"]["correct"] == 1
    assert result["decision"] == "BLOCKED"
    assert (
        "catalog_snapshot_required"
        in evaluate(
            catalog_manifest(), [item], [label()], [baseline(item)], "test", True
        )["blockers"]
    )
    with pytest.raises(ValueError, match="frozen snapshot"):
        evaluate(
            catalog_manifest(),
            [item],
            [label()],
            [baseline(item)],
            "test",
            True,
            snapshot.model_copy(update={"placements": ()}),
        )


@pytest.mark.parametrize(
    ("candidate", "baseline_id"),
    [
        (catalog_candidate(recorded_ms=50, placement_hash="6" * 64), None),
        (catalog_candidate(mobility="movable", status="conflict"), "right"),
        (catalog_candidate(mobility="unknown", status="conflict"), "right"),
        (catalog_candidate(recorded_ms=0), None),
    ],
)
def test_catalog_stale_movable_or_foreign_geometry_is_unknown(candidate, baseline_id):
    policy = catalog_manifest()
    policy = policy.model_copy(
        update={
            "catalog": policy.catalog.model_copy(update={"max_placement_age_ms": 75})
        }
    )
    item = row(baseline_id=baseline_id, candidates=(candidate,))
    assert replay(policy, item)["C"].candidate_id == baseline_id


def test_catalog_same_category_stays_ambiguous_and_future_evidence_rejected():
    candidates = (catalog_candidate(), catalog_candidate("wrong"))
    item = row(
        source="quest",
        observed_category_id="chair",
        baseline_id=None,
        candidates=candidates,
    )
    result = evaluate(
        catalog_manifest(), [item], [label()], [baseline(item)], "test", True
    )
    assert result["assisted_comparisons"]["catalog_only"]["abstained"] == 1
    with pytest.raises(ValidationError, match="future observation"):
        row(baseline_id=None, candidates=(catalog_candidate(recorded_ms=101),))
    with pytest.raises(ValidationError, match="assisted decision outside"):
        row(oracle=AssistedDecision(candidate_id="right", observed_ms=201, cost_ms=0))


def test_catalog_snapshot_hash_and_source_qualification(tmp_path):
    candidate = catalog_candidate()
    item = row(source="quest", baseline_id=None, candidates=(candidate,))
    snapshot = CatalogSnapshot(
        version=1, mapping_version="v1", placements=(candidate.catalog,)
    )
    with pytest.raises(ValidationError, match="duplicate catalog candidate"):
        CatalogSnapshot(
            version=1,
            mapping_version="v1",
            placements=(candidate.catalog, candidate.catalog),
        )
    with pytest.raises(ValueError, match="mapping version mismatch"):
        evaluate(
            catalog_manifest(),
            [item],
            [label()],
            [baseline(item)],
            "test",
            True,
            snapshot.model_copy(update={"mapping_version": "v2"}),
        )
    for source, blocker in (
        (None, "missing_capture_source"),
        ("h40", "unqualified_capture_source"),
    ):
        changed = item.model_copy(update={"source": source})
        result = evaluate(
            catalog_manifest(),
            [changed],
            [label()],
            [baseline(changed)],
            "test",
            True,
            snapshot,
        )
        assert blocker in result["blockers"]
        assert (
            result["assisted_comparisons"]["catalog_only"]["recorded_cost_ms"] is None
        )

    files = {
        "inputs": item.model_dump_json(),
        "truth": label().model_dump_json(),
        "baseline": baseline(item).model_dump_json(),
        "geometry-report": json.dumps({"origin": "fixture"}),
        "catalog-snapshot": snapshot.model_dump_json(),
    }

    def digest(name):
        return hashlib.sha256(files[name].encode()).hexdigest()

    policy = catalog_manifest()
    config = policy.model_copy(
        update={
            "inputs_sha256": digest("inputs"),
            "truth_sha256": digest("truth"),
            "baseline_sha256": digest("baseline"),
            "geometry_report_sha256": digest("geometry-report"),
            "catalog": policy.catalog.model_copy(
                update={"snapshot_sha256": digest("catalog-snapshot")}
            ),
        }
    )
    files["manifest"] = config.model_dump_json()
    report = tmp_path / "report.json"
    args = ["--root", str(tmp_path), "--partition", "test", "--output", str(report)]
    for name, content in files.items():
        path = tmp_path / name
        path.write_text(content)
        args.extend(("--" + name, str(path)))
    assert main(args) == 0
    result = json.loads(report.read_bytes())
    assert result["catalog"]["snapshot_sha256"] == digest("catalog-snapshot")
    report.unlink()
    (tmp_path / "catalog-snapshot").write_text("{}")
    assert main(args) == 2
    assert not report.exists()
