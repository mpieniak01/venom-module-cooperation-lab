"""Regression coverage for independent mask-quality and stage-cost evidence."""

import json

import pytest
from test_perception_foreground_roi import manifest
from test_perception_paired_roi import OTHER, TARGET, label

from venom_module_cooperation_lab.perception.mask_study import (
    MaskDecision,
    MaskRegion,
    evaluate_mask_study,
    main,
)


def generated(key="q", **updates):
    return manifest(
        key,
        **({"data_kind": "synthetic", "annotation_provenance": "synthetic"} | updates),
    )


def region(candidate_id, source, *, synthetic=True, **updates):
    values = {"iou": None, "retained_true": None, "retained_false": None}
    if synthetic and source != "unavailable":
        values = (
            {"iou": 1.0, "retained_true": 4, "retained_false": 0}
            if source == "generator_oracle"
            else {"iou": 0.5, "retained_true": 2, "retained_false": 1}
        )
        values["truth_supported"] = 4
    return MaskRegion(
        candidate_id=candidate_id, mask_source=source, **(values | updates)
    )


def stage(q, method, selected=None, *, source=None, elapsed=4.0, invoked=False):
    synthetic = q.data_kind == "synthetic"
    if source is None:
        source = {
            "baseline": "estimated_grabcut" if synthetic else "semantic_segformer",
            "cheap": "instance_cheap",
            "refined": "instance_refined" if invoked else "instance_cheap",
            "selective": "instance_refined" if invoked else "instance_cheap",
            "oracle": "generator_oracle",
        }[method]
    regions = tuple(
        region(cid, source, synthetic=synthetic)
        for cid in (None, *(item.candidate_id for item in q.candidates))
    )
    status = "supported" if selected else "insufficient_evidence"
    if not q.candidates:
        status = "candidate_missing"
    return MaskDecision(
        version=1,
        query_id=q.query_id,
        method=method,
        candidate_id=selected,
        status=status,
        elapsed_ms=elapsed,
        refined_invoked=invoked,
        regions=regions,
    )


def cohort(q, *, baseline=None, cheap=None, refined="target"):
    base = stage(q, "baseline", baseline)
    first = stage(q, "cheap", cheap, elapsed=2.0)
    second = stage(q, "refined", refined, elapsed=8.0, invoked=True)
    choice = (first if cheap else second).model_copy(
        update={
            "method": "selective",
            "elapsed_ms": first.elapsed_ms + (second.elapsed_ms if not cheap else 0),
        }
    )
    result = [base, first, second, choice]
    if q.data_kind == "synthetic":
        result.append(stage(q, "oracle", "target"))
    return result


def synthetic_label(q, truth="present"):
    return label(q, truth, provenance="synthetic")


def updated(record, **changes):
    return type(record)(**(record.model_dump() | changes))


def test_selective_paired_recovery_cost_and_mask_quality():
    p = generated("p", stratum="changed_background_same")
    n = generated("n", stratum="shared_background_different")
    decisions = cohort(p) + cohort(n, baseline="target", cheap="other", refined=None)
    report = evaluate_mask_study(
        [p, n], decisions, [synthetic_label(p), synthetic_label(n, "absent")]
    )
    summary = report["splits"]["test"]
    methods = summary["methods"]
    assert methods["selective"]["refined_invocations"] == 1
    assert methods["selective"]["refined_invocation_rate"] == 0.5
    assert methods["selective"]["elapsed_ms"] == {
        "count": 2,
        "p50": 6.0,
        "p95": 10.0,
        "max": 10.0,
    }
    assert methods["selective"]["paired_delta_elapsed_ms_to_refined"]["p50"] == -2
    assert methods["selective"]["synthetic"]["correct"] == 1
    assert methods["selective"]["synthetic"]["false_selections"] == 1
    assert methods["selective"]["synthetic"]["gained_over_baseline"] == 1
    quality = methods["selective"]["quality"]
    assert quality["regions"] == quality["available_regions"] == 6
    assert quality["mean_iou_available"] == 0.5
    assert quality["retained_true"] == 12
    assert quality["retained_false"] == 6
    assert quality["feature_precision"] == pytest.approx(2 / 3)
    assert quality["feature_recall"] == 0.5
    assert methods["oracle"]["quality"]["mean_iou_available"] == 1
    assert summary["control_strata"]["changed_background_same"]["queries"] == 1
    assert not report["qualification"]["passed"]


def test_unlabelled_physical_and_synthetic_mixed_report():
    q = manifest("physical", annotation_provenance="automatic")
    g = generated("generated", session_id="generated-session")
    report = evaluate_mask_study([q, g], cohort(q) + cohort(g), [synthetic_label(g)])
    results = report["splits"]["test"]["methods"]
    assert results["oracle"]["queries"] == 1
    assert results["selective"]["physical"] is None
    assert results["selective"]["synthetic"]["correct"] == 1
    assert report["physical_identity_truth_available"] is False
    report = evaluate_mask_study([q], cohort(q))
    assert "oracle" not in report["methods"]
    quality = report["splits"]["test"]["methods"]["selective"]["quality"]
    assert quality["iou"]["count"] == 0
    assert quality["truth_supported"] is None
    assert quality["feature_precision"] is None
    assert quality["feature_recall"] is None


def test_empty_cohort_skips_refinement_and_keeps_unavailable_regions():
    q = generated(candidates=())
    decisions = [
        stage(q, method, source="unavailable", elapsed=1.0)
        for method in ("baseline", "cheap", "refined", "selective", "oracle")
    ]
    report = evaluate_mask_study([q], decisions, [synthetic_label(q, "absent")])
    result = report["splits"]["test"]["methods"]["selective"]
    assert result["refined_invocations"] == 0
    assert result["quality"]["available_regions"] == 0
    assert result["quality"]["mean_iou_available"] is None
    assert result["quality"]["retained_true"] is None


@pytest.mark.parametrize(
    ("updates", "error"),
    [
        ({"iou": 0.2}, "jointly"),
        ({"truth_supported": 1}, "exceeds"),
        ({"mask_source": "unavailable"}, "unavailable"),
        ({"mask_source": "generator_oracle"}, "exact"),
    ],
)
def test_region_quality_contract(updates, error):
    if updates == {"iou": 0.2}:
        fixture = region(None, "semantic_segformer", synthetic=False)
    else:
        fixture = region(None, "instance_cheap")
    with pytest.raises(ValueError, match=error):
        updated(fixture, **updates)


def test_wrong_decision_and_unavailable_competitor_rejected():
    q = generated()
    choice = stage(q, "cheap", "target")
    with pytest.raises(ValueError, match="differs from decision"):
        updated(choice, candidate_id=None)
    with pytest.raises(ValueError, match="only run"):
        updated(choice, refined_invoked=True)
    regions = (*choice.regions[:-1], region("other", "unavailable"))
    with pytest.raises(ValueError, match="all competing"):
        updated(choice, regions=regions)


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: rows[:-1],
        lambda rows: rows + [rows[0]],
        lambda rows: rows + [updated(rows[0], query_id="foreign")],
        lambda rows: [updated(rows[0], regions=rows[0].regions[:-1]), *rows[1:]],
        lambda rows: [
            updated(rows[0], regions=(*rows[0].regions, rows[0].regions[0])),
            *rows[1:],
        ],
        lambda rows: [
            rows[0],
            updated(
                rows[1],
                regions=tuple(
                    region(r.candidate_id, "generator_oracle") for r in rows[1].regions
                ),
            ),
            *rows[2:],
        ],
        lambda rows: [
            *rows[:3],
            updated(rows[3], refined_invoked=False, regions=rows[1].regions),
            rows[4],
        ],
        lambda rows: [*rows[:3], updated(rows[3], elapsed_ms=8.0), rows[4]],
        lambda rows: [*rows[:3], updated(rows[3], candidate_id="other"), rows[4]],
    ],
)
def test_paired_alignment_stage_and_source_invariants(change):
    q = generated()
    rows = change(cohort(q))
    truth = [synthetic_label(q)]
    with pytest.raises(ValueError):
        evaluate_mask_study([q], rows, truth)


def test_truth_support_denominator_cannot_change_with_stage():
    q = generated()
    rows = cohort(q)
    base = rows[0]
    rows[0] = updated(
        base, regions=(updated(base.regions[0], truth_supported=5), *base.regions[1:])
    )
    truth = [synthetic_label(q)]
    with pytest.raises(ValueError, match="denominator"):
        evaluate_mask_study([q], rows, truth)


def test_ineligible_refinement_cannot_run_and_eligible_cannot_skip():
    q = generated(candidates=())
    rows = [
        stage(q, method, source="unavailable")
        for method in ("baseline", "cheap", "refined", "selective", "oracle")
    ]
    rows[2] = updated(rows[2], refined_invoked=True)
    truth = [synthetic_label(q, "absent")]
    with pytest.raises(ValueError, match="work limit"):
        evaluate_mask_study([q], rows, truth)
    q = generated()
    rows = cohort(q)
    rows[2] = updated(rows[1], method="refined")
    truth = [synthetic_label(q)]
    with pytest.raises(ValueError, match="every eligible"):
        evaluate_mask_study([q], rows, truth)


def test_no_work_must_reproduce_cheap_stage_exactly():
    q = generated(candidates=())
    rows = [
        stage(q, method, source="unavailable")
        for method in ("baseline", "cheap", "refined", "selective", "oracle")
    ]
    rows[2] = updated(rows[2], elapsed_ms=0)
    truth = [synthetic_label(q, "absent")]
    with pytest.raises(ValueError, match="chosen stage"):
        evaluate_mask_study([q], rows, truth)


def test_invalid_manifest_and_label_provenance():
    q = generated()
    rows = cohort(q)
    truth = synthetic_label(q)
    for queries, labels in (
        ([], []),
        ([q, q], [truth]),
        ([q], [truth, truth]),
        ([q], [updated(truth, query_id="outside")]),
        ([q], None),
        ([q], [label(q)]),
    ):
        with pytest.raises(ValueError):
            evaluate_mask_study(queries, rows, labels)
    physical = manifest()
    physical_rows = cohort(physical)
    with pytest.raises(ValueError, match="synthetic truth"):
        evaluate_mask_study([physical], physical_rows, [truth])
    physical = manifest(annotation_provenance="automatic")
    physical_rows = cohort(physical) + [cohort(q)[4]]
    with pytest.raises(ValueError, match="only valid"):
        evaluate_mask_study([physical], physical_rows)


def test_missing_region_and_quality_validation():
    q = generated(candidates=(TARGET, updated(OTHER, detector_roi=None)))
    rows = cohort(q)
    truth = [synthetic_label(q)]
    with pytest.raises(ValueError, match="outside available"):
        evaluate_mask_study([q], rows, truth)
    q = generated()
    rows = cohort(q)
    rows[0] = updated(
        rows[0],
        regions=(
            region(None, "estimated_grabcut", synthetic=False),
            *rows[0].regions[1:],
        ),
    )
    truth = [synthetic_label(q)]
    with pytest.raises(ValueError, match="synthetic quality"):
        evaluate_mask_study([q], rows, truth)
    q = manifest()
    rows = cohort(q)
    rows[0] = updated(
        rows[0],
        regions=(region(None, "semantic_segformer"), *rows[0].regions[1:]),
    )
    with pytest.raises(ValueError, match="physical mask truth"):
        evaluate_mask_study([q], rows)


def test_split_leakage_and_qualification_uses_selective_physical_only():
    dev = manifest("dev", split="dev", session_id="dev-s")
    test = [manifest(f"p{i}", session_id=f"s{i % 3}") for i in range(36)] + [
        manifest(f"n{i}", session_id=f"s{i % 3}") for i in range(18)
    ]
    truth = [
        label(dev),
        *[label(q) for q in test[:36]],
        *[
            label(q, "absent" if i % 2 else "ambiguous")
            for i, q in enumerate(test[36:])
        ],
    ]
    decisions = (
        cohort(dev)
        + [item for q in test[:36] for item in cohort(q)]
        + [item for q in test[36:] for item in cohort(q, refined=None)]
    )
    report = evaluate_mask_study([dev, *test], decisions, truth)
    assert report["qualification"]["passed"]
    assert report["qualification"]["selective_recovery_rate_present"] == 1
    leaked = updated(test[0], session_id="dev-s")
    leaked_rows = cohort(dev) + cohort(leaked)
    with pytest.raises(ValueError, match="shared between splits"):
        evaluate_mask_study([dev, leaked], leaked_rows, truth[:2])
    report = evaluate_mask_study([dev, *test], decisions, truth[:-1])
    assert not report["qualification"]["passed"]


def test_cli_success_invalid_input(tmp_path, capsys):
    q = generated()
    files = []
    for path, records in (
        ("queries", [q]),
        ("decisions", cohort(q)),
        ("labels", [synthetic_label(q)]),
    ):
        target = tmp_path / path
        target.write_text(
            "\n".join(record.model_dump_json() for record in records),
            encoding="utf-8",
        )
        files.extend([f"--{path}", str(target)])
    assert main(["--root", str(tmp_path), *files]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == 1
    (tmp_path / "decisions").write_text("{}", encoding="utf-8")
    assert main(["--root", str(tmp_path), *files]) == 2
    assert "Invalid mask study inputs." in capsys.readouterr().err


def test_missing_masks_zero_adjusted_iou_and_known_truth_feature_recall():
    q = generated()
    rows = cohort(q)
    base = rows[0]
    rows[0] = updated(base, regions=(region(None, "unavailable"), *base.regions[1:]))
    result = evaluate_mask_study([q], rows, [synthetic_label(q)])
    quality = result["splits"]["test"]["methods"]["baseline"]["quality"]
    assert quality["mean_iou_available"] == 0.5
    assert quality["mean_iou_all_detector_regions"] == pytest.approx(1 / 3)
    assert quality["synthetic_detector_regions"] == 3
    assert quality["feature_recall_conditional"] == 0.5
    assert quality["known_truth_regions"] == 3
    assert quality["known_truth_supported"] == 12
    assert quality["feature_recall_known_truth_regions"] == pytest.approx(1 / 3)


def test_optional_denominator_cannot_hide_retained_feature_overcount():
    q = generated()
    rows = cohort(q)
    base = rows[0]
    rows[0] = updated(
        base,
        regions=(
            updated(base.regions[0], truth_supported=None, retained_true=5),
            *base.regions[1:],
        ),
    )
    truth = [synthetic_label(q)]
    with pytest.raises(ValueError, match="paired truth denominator"):
        evaluate_mask_study([q], rows, truth)
