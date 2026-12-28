"""Offline cross-view ROI study contracts and qualification controls."""

import json

import pytest

from venom_module_cooperation_lab.perception.paired_roi import (
    CandidateROI,
    ROIDecision,
    ROILabel,
    ROIQuery,
    evaluate_paired_roi,
    main,
)

ROI = (0.1, 0.2, 0.6, 0.8)
TARGET = CandidateROI(candidate_id="target", detector_roi=ROI, manual_roi=ROI)
OTHER = CandidateROI(candidate_id="other", detector_roi=ROI, manual_roi=ROI)


def query(key="q", **updates):
    values = {
        "version": 1,
        "query_id": key,
        "session_id": "s1",
        "split": "test",
        "reference_origin_id": f"ref-{key}",
        "candidate_origin_id": f"cand-{key}",
        "reference_source": "rider",
        "candidate_source": "xiaomi",
        "data_kind": "physical",
        "reference_detector_roi": ROI,
        "reference_manual_roi": ROI,
        "candidates": (TARGET, OTHER),
        "annotation_provenance": "independent_manual",
        "annotation_id": f"annotation-{key}",
        "calibration_state": "independently_validated",
        "calibration_id": "planar",
    }
    return ROIQuery(**(values | updates))


def decision(q, method, selected=None, **updates):
    values = {
        "version": 1,
        "query_id": q.query_id,
        "method": method,
        "candidate_id": selected,
        "status": "supported" if selected else "insufficient_evidence",
        "elapsed_ms": 3.0,
    }
    return ROIDecision(**(values | updates))


def pair(q, detector=None, manual=None):
    return [decision(q, "detector", detector), decision(q, "manual", manual)]


def label(q, truth="present", **updates):
    values = {
        "version": 1,
        "query_id": q.query_id,
        "provenance": "independent_physical",
        "label_id": f"label-{q.query_id}",
        "reference_instance_id": f"object-{q.query_id}",
        "truth": truth,
        "target_candidate_id": "target" if truth == "present" else None,
        "reference_visibility": "visible",
        "target_visibility": {
            "present": "visible",
            "absent": "not_visible",
            "ambiguous": "unknown",
        }[truth],
    }
    return ROILabel(**(values | updates))


def test_unlabelled_physical_diagnostic_reports_no_physical_accuracy():
    q = query(
        split="dev",
        annotation_provenance="unavailable",
        annotation_id=None,
        reference_manual_roi=None,
        candidates=(
            CandidateROI(candidate_id="target", detector_roi=ROI, manual_roi=None),
        ),
        calibration_state="proposed",
    )
    decisions = [
        decision(q, "detector", "target"),
        decision(q, "manual", status="reference_unavailable", elapsed_ms=None),
    ]
    report = evaluate_paired_roi([q], decisions)
    assert report["physical_identity_truth_available"] is False
    dev = report["splits"]["dev"]
    assert dev["physical"] is None
    assert dev["synthetic_controls"] is None
    methods = dev["diagnostics"]["methods"]
    assert methods["detector"]["selected"] == 1
    assert methods["detector"]["elapsed_ms"]["p95"] == 3.0
    assert methods["manual"]["reference_regions"] == 0
    assert methods["manual"]["abstained"] == 1
    assert methods["manual"]["elapsed_ms"]["count"] == 0
    assert dev["sessions"]["s1"]["physical"] is None
    assert report["qualification"]["passed"] is False


def test_diagnostics_count_distinct_source_directions_by_split_and_session():
    queries = [
        query("q1"),
        query("q2", session_id="s2"),
        query("q3", reference_source="xiaomi", candidate_source="rider"),
        query("q4", reference_source="a->b", candidate_source="c"),
        query("q5", reference_source="a", candidate_source="b->c"),
        query("q6", split="dev", session_id="s3"),
    ]
    report = evaluate_paired_roi(queries, [item for q in queries for item in pair(q)])
    test = report["splits"]["test"]
    forward = {"reference_source": "rider", "candidate_source": "xiaomi", "queries": 1}
    reverse = {"reference_source": "xiaomi", "candidate_source": "rider", "queries": 1}
    structural = [
        {"reference_source": "a", "candidate_source": "b->c", "queries": 1},
        {"reference_source": "a->b", "candidate_source": "c", "queries": 1},
    ]
    assert test["diagnostics"]["source_directions"] == [
        *structural,
        forward | {"queries": 2},
        reverse,
    ]
    assert test["sessions"]["s1"]["diagnostics"]["source_directions"] == [
        *structural,
        forward,
        reverse,
    ]
    assert test["sessions"]["s2"]["diagnostics"]["source_directions"] == [forward]
    assert report["splits"]["dev"]["diagnostics"]["source_directions"] == [forward]


def test_synthetic_and_automatic_labels_do_not_qualify_physical():
    synthetic = query(
        "synthetic",
        data_kind="synthetic",
        annotation_provenance="synthetic",
    )
    automatic = query("automatic", annotation_provenance="automatic")
    report = evaluate_paired_roi(
        [synthetic, automatic],
        pair(synthetic, None, "target") + pair(automatic, None, "target"),
        [
            label(synthetic, provenance="synthetic"),
            label(automatic, provenance="automatic"),
        ],
    )
    test = report["splits"]["test"]
    assert report["physical_identity_truth_available"] is False
    assert test["physical"] is None
    assert test["synthetic_controls"]["methods"]["manual"]["recovery_rate_present"] == 1
    assert test["diagnostics"]["label_provenance"] == {"synthetic": 1, "automatic": 1}
    assert not report["qualification"]["passed"]
    assert not report["qualification"]["checks"]["independent_labels_complete"]


def _qualification_data():
    queries = [query(f"q{i}", session_id=f"s{i % 3}") for i in range(38)]
    decisions = [
        item
        for index, q in enumerate(queries)
        for item in pair(
            q, "target" if index < 24 else None, "target" if index < 36 else None
        )
    ]
    labels = [label(q) for q in queries[:36]] + [
        label(queries[36], "absent"),
        label(queries[37], "ambiguous"),
    ]
    return queries, decisions, labels


def test_qualification_requires_positive_recovery_and_safety_controls():
    queries, decisions, labels = _qualification_data()
    test_only = evaluate_paired_roi(queries, decisions, labels)
    assert not test_only["qualification"]["passed"]
    assert not test_only["qualification"]["checks"]["physical_dev_scope_complete"]

    dev = query("dev", split="dev", session_id="dev-session")
    queries.append(dev)
    decisions[:0] = pair(dev)
    labels.append(label(dev))
    report = evaluate_paired_roi(queries, decisions, labels)
    assert report["qualification"]["passed"]
    assert report["qualification"]["checks"]["physical_dev_scope_complete"]
    assert report["qualification"]["present_queries"] == 36
    assert report["qualification"]["present_sessions"] == 3
    assert report["qualification"]["manual_recovery_rate_present"] == 1
    assert report["qualification"]["net_gain_rate_present"] == pytest.approx(1 / 3)
    methods = report["splits"]["test"]["physical"]["methods"]
    assert methods["manual"]["necessary_abstain"] == 2
    assert methods["detector"]["unnecessary_abstain"] == 12

    labels[-1] = label(dev, provenance="automatic")
    incomplete_dev = evaluate_paired_roi(queries, decisions, labels)
    assert not incomplete_dev["qualification"]["checks"]["physical_dev_scope_complete"]
    labels[-1] = label(dev)

    decisions[-1] = decision(queries[-2], "manual", "other")
    rejected = evaluate_paired_roi(queries, decisions, labels)
    assert not rejected["qualification"]["passed"]
    assert rejected["qualification"]["manual_false_selections"] == 1
    assert (
        rejected["splits"]["test"]["physical"]["methods"]["manual"]["counts"][
            "unjustified"
        ]
        == 1
    )

    # Synthetic/automatic provenance cannot be used to pass a physical holdout.
    labels[0] = label(queries[0], provenance="automatic")
    partial = evaluate_paired_roi(queries, decisions, labels)
    assert not partial["qualification"]["checks"]["independent_labels_complete"]
    assert partial["qualification"]["present_queries"] == 35


def test_visibility_opportunities_and_paired_losses_are_distinct():
    q0 = query("0")
    q1 = query("1", candidates=(), annotation_provenance="independent_manual")
    q2 = query("2", candidates=(OTHER,))
    q3 = query("3")
    q4 = query("4")
    decisions = (
        pair(q0, "target", None)
        + [
            decision(q1, "detector", status="candidate_missing"),
            decision(q1, "manual", status="candidate_missing"),
        ]
        + pair(q2, None, "other")
        + pair(q3, None, "target")
        + pair(q4, "other", None)
    )
    labels = [
        label(q0),
        label(q1, target_candidate_id=None),
        label(q2, "absent"),
        label(q3),
        label(q4, "ambiguous", reference_visibility="unknown"),
    ]
    report = evaluate_paired_roi([q0, q1, q2, q3, q4], decisions, labels)
    physical = report["splits"]["test"]["physical"]
    assert physical["truth_counts"] == {"present": 3, "absent": 1, "ambiguous": 1}
    assert physical["reference_visibility"]["unknown"] == 1
    assert physical["target_visibility"]["not_visible"] == 1
    assert physical["present_without_candidate"] == 1
    manual = physical["methods"]["manual"]
    assert manual["target_region_opportunities"] == 2
    assert manual["counts"] == {
        "correct": 1,
        "wrong": 1,
        "unjustified": 0,
        "abstain": 3,
    }
    assert manual["necessary_abstain"] == 2
    assert manual["unnecessary_abstain"] == 1
    assert manual["precision"] == 0.5
    assert physical["paired_to_detector"] == {
        "gained": 1,
        "lost": 1,
        "net": 0,
        "gain_rate_present": 0.0,
    }


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"reference_detector_roi": (0.6, 0.2, 0.1, 0.8)}, "positive area"),
        ({"reference_manual_roi": (0.1, 0.2, 1.6, 0.8)}, "less than or equal"),
        ({"candidate_source": "rider"}, "distinct sources"),
        ({"candidate_origin_id": "ref-q"}, "distinct capture"),
        ({"candidates": (TARGET, TARGET)}, "duplicate candidate"),
        ({"annotation_id": None}, "annotation state"),
        (
            {"annotation_provenance": "unavailable", "annotation_id": None},
            "no annotation",
        ),
        ({"data_kind": "synthetic"}, "synthetic regions"),
        ({"calibration_state": "unavailable"}, "calibration state"),
        ({"calibration_id": None}, "calibration state"),
    ],
)
def test_invalid_query_contracts(updates, message):
    with pytest.raises(ValueError, match=message):
        query(**updates)


@pytest.mark.parametrize(
    ("detector_roi", "manual_roi", "message"),
    [
        (None, None, "no region"),
        ((0.1, 0.6, 0.8, 0.2), ROI, "positive area"),
        (ROI, (0.8, 0.1, 0.1, 0.8), "positive area"),
    ],
)
def test_invalid_candidate_regions(detector_roi, manual_roi, message):
    with pytest.raises(ValueError, match=message):
        CandidateROI(
            candidate_id="target", detector_roi=detector_roi, manual_roi=manual_roi
        )


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"reference_visibility": "unknown"}, "requires both views"),
        ({"target_visibility": "not_visible"}, "requires both views"),
        ({"truth": "ambiguous", "target_candidate_id": "target"}, "cannot identify"),
        (
            {
                "truth": "absent",
                "target_candidate_id": None,
                "target_visibility": "unknown",
            },
            "absent truth",
        ),
    ],
)
def test_invalid_label_visibility(updates, message):
    q = query()
    with pytest.raises(ValueError, match=message):
        label(q, **updates)


def test_checks_label_candidate_coverage_and_provenance():
    q = query()
    decisions = pair(q)
    with pytest.raises(ValueError, match="coverage"):
        evaluate_paired_roi([q], decisions, [])
    duplicate = [label(q), label(q)]
    with pytest.raises(ValueError, match="coverage"):
        evaluate_paired_roi([q], decisions, duplicate)
    outside = [label(q, target_candidate_id="unknown")]
    with pytest.raises(ValueError, match="outside query"):
        evaluate_paired_roi([q], decisions, outside)
    synthetic = query("s", data_kind="synthetic", annotation_provenance="synthetic")
    synthetic_decisions = pair(synthetic)
    mislabeled = [label(synthetic)]
    with pytest.raises(ValueError, match="independent physical"):
        evaluate_paired_roi([synthetic], synthetic_decisions, mislabeled)


@pytest.mark.parametrize(
    ("query_updates", "label_updates", "message"),
    [
        ({"session_id": "s1"}, {}, "session_id"),
        ({"reference_origin_id": "cand-q"}, {}, "origin_id"),
        ({}, {"reference_instance_id": "object-q"}, "reference_instance_id"),
    ],
)
def test_rejects_split_leakage(query_updates, label_updates, message):
    dev = query(split="dev")
    test = query("test", **({"session_id": "s2"} | query_updates))
    decisions = pair(dev) + pair(test)
    labels = [label(dev), label(test, **label_updates)]
    with pytest.raises(ValueError, match=message):
        evaluate_paired_roi([dev, test], decisions, labels)


def test_disjoint_splits_succeed():
    dev = query(split="dev")
    test = query("test", session_id="s2")
    result = evaluate_paired_roi(
        [dev, test], pair(dev) + pair(test), [label(dev), label(test)]
    )
    assert set(result["splits"]) == {"dev", "test"}


def test_incomplete_or_duplicate_records_fail_closed():
    q = query()
    decisions = pair(q)
    with pytest.raises(ValueError, match="empty manifest"):
        evaluate_paired_roi([], [])
    with pytest.raises(ValueError, match="duplicate query"):
        evaluate_paired_roi([q, q], decisions)
    with pytest.raises(ValueError, match="both method"):
        evaluate_paired_roi([q], decisions[:1])
    with pytest.raises(ValueError, match="duplicate method"):
        evaluate_paired_roi([q], decisions + decisions[:1])
    outside = decisions + pair(query("other"))
    with pytest.raises(ValueError, match="outside manifest"):
        evaluate_paired_roi([q], outside)
    unavailable = pair(q, "unknown", None)
    with pytest.raises(ValueError, match="available method"):
        evaluate_paired_roi([q], unavailable)
    with pytest.raises(ValueError, match="evidence status"):
        decision(q, "detector", "target", status="ambiguous")
    with pytest.raises(ValueError, match="Input should be"):
        decision(q, "another_method")
    with pytest.raises(ValueError, match="greater than or equal"):
        decision(q, "detector", elapsed_ms=-1)


def test_method_region_status_constraints():
    q = query(reference_manual_roi=None)
    invalid = pair(q)
    with pytest.raises(ValueError, match="no reference"):
        evaluate_paired_roi([q], invalid)
    report = evaluate_paired_roi(
        [q],
        [
            decision(q, "detector"),
            decision(q, "manual", status="reference_unavailable"),
        ],
    )
    assert (
        report["splits"]["test"]["diagnostics"]["methods"]["manual"][
            "reference_regions"
        ]
        == 0
    )

    q = query(candidates=())
    invalid = pair(q)
    with pytest.raises(ValueError, match="requires missing"):
        evaluate_paired_roi([q], invalid)
    q = query()
    invalid = [
        decision(q, "detector", status="candidate_missing"),
        decision(q, "manual"),
    ]
    with pytest.raises(ValueError, match="nonempty"):
        evaluate_paired_roi([q], invalid)

    q = query(
        candidates=(
            CandidateROI(candidate_id="target", detector_roi=None, manual_roi=ROI),
        )
    )
    invalid = pair(q)
    with pytest.raises(ValueError, match="no available candidate"):
        evaluate_paired_roi([q], invalid)
    report = evaluate_paired_roi(
        [q],
        [
            decision(q, "detector", status="candidate_unavailable"),
            decision(q, "manual", "target"),
        ],
        [label(q)],
    )
    assert (
        report["splits"]["test"]["physical"]["methods"]["detector"][
            "target_region_opportunities"
        ]
        == 0
    )


def _write(path, records):
    path.write_text("".join(record.model_dump_json() + "\n" for record in records))


def test_cli_valid_and_invalid(tmp_path, capsys):
    q = query()
    queries = tmp_path / "queries.jsonl"
    decisions = tmp_path / "decisions.jsonl"
    labels = tmp_path / "labels.jsonl"
    _write(queries, [q])
    _write(decisions, pair(q, None, "target"))
    _write(labels, [label(q)])
    argv = [
        "--root",
        str(tmp_path),
        "--queries",
        str(queries),
        "--decisions",
        str(decisions),
    ]
    assert main(argv) == 0
    assert (
        json.loads(capsys.readouterr().out)["physical_identity_truth_available"]
        is False
    )
    assert main(argv + ["--labels", str(labels)]) == 0
    assert (
        json.loads(capsys.readouterr().out)["physical_identity_truth_available"] is True
    )
    queries.write_text("secret invalid content\n")
    assert main(argv) == 2
    error = capsys.readouterr().err
    assert "Invalid paired ROI" in error
    assert "secret" not in error
