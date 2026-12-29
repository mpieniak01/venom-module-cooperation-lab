"""Independent V21 spatial receipt, exposure, and selection regression checks."""

import json

import pytest
from test_perception_foreground_roi import manifest
from test_perception_mask_study import generated, synthetic_label, updated
from test_perception_partial_evidence_study import (
    METHODS,
    cohort,
    cost,
    decision,
    fixture,
    pair,
    region,
)

from venom_module_cooperation_lab.perception.spatial_evidence_study import (
    FixturePairCondition,
    OracleSpatialPair,
    SpatialEvidenceDecision,
    SpatialEvidencePair,
    evaluate_spatial_evidence_study,
    main,
)


def spatial(pair, *, selected=None, **changes):
    return SpatialEvidencePair(
        **(
            {
                "version": 1,
                "query_id": pair.query_id,
                "candidate_id": pair.candidate_id,
                "truth": pair.truth,
                "v21_status": "consistent",
                "v21_shape_score": 0.9,
                "v21_appearance_score": 0.9,
                "v21_partial": False,
                "v21_reason": "compatible_spatial_foreground",
                "v21_elapsed_ms": 0.5,
                "baseline_preserved": selected == pair.candidate_id,
                "veto_applied": False,
            }
            | changes
        )
    )


def selection(old, comparisons, **changes):
    return SpatialEvidenceDecision(
        **(
            old.model_dump()
            | {
                "method": "v21_selective",
                "elapsed_ms": old.elapsed_ms
                + sum(p.v21_elapsed_ms for p in comparisons),
            }
            | changes
        )
    )


def incompatible(p, *, veto=False):
    return updated(
        p,
        v21_status="inconsistent",
        v21_appearance_score=0.1,
        v21_reason="spatial_appearance_conflict",
        veto_applied=veto,
    )


def spatial_fixture(q, *, prior=False, selected="target", veto=False, physical=False):
    rows, pairs = fixture(
        q, prior=prior, selected=selected, veto=veto, physical=physical
    )
    before = rows[3]
    new = [
        spatial(
            p,
            selected=before.candidate_id,
        )
        for p in pairs
    ]
    accepted = before.candidate_id or selected
    after = selection(
        before,
        new,
        candidate_id=accepted,
        status="supported" if accepted is not None else before.status,
    )
    return rows, pairs, after, new


def condition(q, cid, *, stratum="combined", case="similar_competitor", **changes):
    return FixturePairCondition(
        **(
            {
                "version": 1,
                "query_id": q.query_id,
                "candidate_id": cid,
                "stratum": stratum,
                "case": case,
                "similar_different": cid == "other" and case == "similar_competitor",
                "identical_twin": case == "identical_twins",
                "perspective_change": stratum != "photometric",
                "photometric_change": stratum in {"combined", "photometric"},
                "reference_native_min_side": 32,
                "candidate_native_min_side": 32 if cid == "target" else 60,
                "reference_partial": True,
                "candidate_partial": False,
            }
            | changes
        )
    )


def single(q, *, prior=False, selected="target", veto=False, physical=False):
    rows, pairs, after, new = spatial_fixture(
        q, prior=prior, selected=selected, veto=veto, physical=physical
    )
    return (
        [q],
        rows,
        pairs,
        [cost(q)],
        [after],
        new,
        None if physical else [synthetic_label(q)],
    )


def summary(*args):
    return evaluate_spatial_evidence_study(*args)["splits"]["test"]


def test_new_context_selection_and_retention_despite_conflict():
    a = generated("a")
    b = generated("b")
    first = single(a, veto=True)
    second = single(b, prior=True)
    second[5][0] = incompatible(second[5][0])
    args = [lhs + rhs for lhs, rhs in zip(first, second, strict=True)]
    report = summary(*args)
    assert report["selective_gate"]["new_ids_accepted"] == 1
    assert report["selective_gate"]["prior_ids_preserved"] == 1
    assert report["selective_gate"]["prior_ids_with_spatial_disagreement"] == 1
    assert report["cost"]["pairs"] == 4
    assert report["cost"]["p95_ratio"] == 1.125
    assert report["methods"]["v20_selective"]["synthetic"]["correct"] == 1
    assert report["methods"]["v21_selective"]["synthetic"]["correct"] == 2
    assert report["v21_protocol_checks"]["H3"]["correct_id_gain"] == 0.5
    assert report["v21_protocol_checks"]["H3"]["checks"]["id_gain_at_least_5pp"] is None
    assert report["mask_trace_unchanged"] is True


def test_spatial_veto_and_historical_same_stratum_not_fresh():
    q = generated("old", stratum="combined_similar_competitor")
    args = single(q, selected="other", veto=True)
    args[5][1] = incompatible(args[5][1], veto=True)
    args[4][0] = selection(args[1][3], args[5])
    report = summary(*args)
    assert report["selective_gate"]["new_ids_accepted"] == 0
    assert report["selective_gate"]["different_context_candidates_vetoed"] == 1
    assert report["cross_view_evidence"]["v20"]["different"]["pairs"] == 1
    assert report["fresh_condition_evidence"]["combined"]["v20"]["pairs"] == 0
    assert report["cross_view_evidence"]["v21"]["similar_different"]["pairs"] == 0
    assert report["v21_protocol_checks"]["H1"]["passed"] is False


def test_fresh_hypotheses_require_exposure_and_exact_paired_baseline():
    cases = []
    conditions = []
    for i in range(20):
        q = generated(f"v21_{i}", stratum="combined_similar_competitor")
        args = single(q, veto=True)
        args[5][1] = incompatible(args[5][1])
        cases.append(args)
        conditions.extend(condition(q, cid) for cid in ("target", "other"))
    args = [sum(value, []) for value in zip(*cases, strict=True)]
    report = summary(*args, conditions)
    checks = report["v21_protocol_checks"]
    assert all(checks[h]["passed"] for h in ("H1", "H2", "H3", "H4_cost_and_trace"))
    assert report["cross_view_evidence"]["v21"]["similar_different"]["pairs"] == 20
    assert (
        report["cross_view_evidence"]["v21"]["similar_different"]["comparable_pairs"]
        == 20
    )
    assert report["fresh_visibility_evidence"]["true_partial"]["v21"]["pairs"] == 40
    assert report["fresh_visibility_evidence"]["small_native_roi"]["v21"]["pairs"] == 40
    assert checks["H3"]["correct_id_gain"] == 1.0


@pytest.mark.parametrize("fresh_gain", [False, True])
def test_mixed_history_does_not_disable_fresh_gain_gate(fresh_gain):
    fresh = generated("v21_fresh", stratum="combined_similar_competitor")
    history = generated("history")
    fresh_receipts = single(fresh, prior=not fresh_gain, veto=fresh_gain)
    historical_receipts = single(history, veto=not fresh_gain, prior=fresh_gain)
    args = [
        left + right
        for left, right in zip(fresh_receipts, historical_receipts, strict=True)
    ]
    report = summary(*args, [condition(fresh, cid) for cid in ("target", "other")])
    h3 = report["v21_protocol_checks"]["H3"]
    assert h3["positive_queries"] == 2
    assert h3["gained_correct"] == 1
    assert h3["correct_id_gain"] == 0.5
    assert h3["checks"]["id_gain_at_least_5pp"] is fresh_gain
    assert h3["passed"] is fresh_gain
    assert h3["fresh_identity_gain"] == {
        "positive_queries": 1,
        "gained_correct": int(fresh_gain),
        "lost_correct": 0,
        "correct_id_gain": float(fresh_gain),
    }


def test_zero_cost_early_stop_satisfies_h4_without_ratio():
    q = generated("zero", reference_detector_roi=None)
    old = [
        updated(decision(q, method, (), status="reference_unavailable"), elapsed_ms=0.0)
        for method in METHODS
    ]
    after = selection(old[3], [])
    report = summary([q], old, [], [], [after], [], [synthetic_label(q)])
    assert report["cost"]["p95_ratio"] is None
    assert report["cost"]["p95_at_most_twice"] is True
    assert report["v21_protocol_checks"]["H4_cost_and_trace"]["passed"] is True


def test_manifest_pair_without_comparator_counts_unavailable():
    q = generated(
        "v21_stop",
        stratum="combined_similar_competitor",
        reference_detector_roi=None,
    )
    old = [decision(q, m, (), status="reference_unavailable") for m in METHODS]
    after = selection(old[3], [])
    conditions = [condition(q, cid) for cid in ("target", "other")]
    report = summary([q], old, [], [], [after], [], [synthetic_label(q)], conditions)
    same = report["cross_view_evidence"]["v21"]["same"]
    assert same["pairs"] == 1
    assert same["processed_pairs"] == 0
    assert same["availability_rate"] == 0.0
    assert same["consistency_rate_comparable"] is None
    assert report["cost"]["pairs"] == 0
    assert report["cross_view_evidence"]["v21_reason_counts"] == {"not_processed": 2}


def test_missing_masks_require_invalid_reason():
    q = generated()
    regions = (region(None, "unavailable"), region("target"), region("other"))
    old = cohort(q, regions, regions)
    pairs = [
        pair(
            q,
            cid,
            truth=truth,
            v20_status="unavailable",
            v20_reason="invalid_or_missing_region",
            v20_shape_score=None,
            v20_appearance_score=None,
            v20_partial=False,
        )
        for cid, truth in (("target", "same"), ("other", "different"))
    ]
    new = [spatial(p) for p in pairs]
    after = selection(old[3], new)
    labels = [synthetic_label(q)]
    costs = [cost(q)]
    with pytest.raises(ValueError, match="requires estimated"):
        summary([q], old, pairs, costs, [after], new, labels)
    new = [
        updated(
            p,
            v21_status="unavailable",
            v21_reason="invalid_or_missing_region",
            v21_shape_score=None,
            v21_appearance_score=None,
        )
        for p in new
    ]
    report = summary([q], old, pairs, costs, [after], new, labels)
    assert report["cross_view_evidence"]["v21"]["comparable_pairs"] == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"v21_shape_score": None},
        {"v21_status": "unavailable"},
        {"v21_reason": "ambiguous_spatial_alignment"},
        {"v21_appearance_score": 1.1},
        {"v21_appearance_score": 0.57},
        {"v21_shape_score": 0.54},
        {"v21_shape_score": 0.44, "v21_partial": True},
        {"v21_shape_score": None, "v21_appearance_score": None},
        {
            "v21_status": "unavailable",
            "v21_reason": "invalid_or_missing_region",
            "v21_shape_score": None,
            "v21_appearance_score": None,
            "v21_partial": True,
        },
        {
            "v21_appearance_score": 0.1,
            "v21_partial": True,
            "v21_status": "inconsistent",
            "v21_reason": "spatial_appearance_conflict",
        },
        {"v21_elapsed_ms": float("inf")},
    ],
)
def test_invalid_score_reason_and_status(changes):
    q = generated()
    baseline = pair(q, "target", truth="same")
    with pytest.raises(ValueError):
        spatial(baseline, **changes)


@pytest.mark.parametrize(
    "changes",
    [
        {"v21_shape_score": 0.55, "v21_appearance_score": 0.76},
        {"v21_shape_score": 0.45, "v21_appearance_score": 0.76, "v21_partial": True},
        {
            "v21_appearance_score": 0.57,
            "v21_status": "inconsistent",
            "v21_reason": "spatial_appearance_conflict",
        },
        {
            "v21_appearance_score": 0.57,
            "v21_status": "unavailable",
            "v21_reason": "inconclusive_spatial_pair",
            "v21_partial": True,
        },
        {
            "v21_appearance_score": 0.76,
            "v21_status": "unavailable",
            "v21_reason": "ambiguous_spatial_alignment",
        },
        {
            "v21_shape_score": 0.54,
            "v21_appearance_score": None,
            "v21_status": "unavailable",
            "v21_reason": "insufficient_spatial_overlap",
        },
        {
            "v21_shape_score": None,
            "v21_appearance_score": None,
            "v21_status": "unavailable",
            "v21_reason": "weak_spatial_evidence",
        },
    ],
)
def test_valid_score_reason_boundaries(changes):
    q = generated()
    assert spatial(pair(q, "target", truth="same"), **changes).candidate_id == "target"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"truth": "different"}, "truth differs"),
        ({"baseline_preserved": True}, "retention receipt"),
        ({"veto_applied": True}, "spatial veto"),
        ({"candidate_id": "extra"}, "comparisons must uniquely cover"),
        ({"query_id": "extra"}, "comparisons must uniquely cover"),
    ],
)
def test_pair_mutations_fail(changes, message):
    args = single(generated(), veto=True)
    args[5][0] = updated(args[5][0], **changes)
    with pytest.raises(ValueError, match=message):
        summary(*args)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"candidate_id": "other"}, "selection must preserve"),
        (
            {"candidate_id": None, "status": "insufficient_evidence"},
            "selection must preserve",
        ),
        ({"elapsed_ms": 8.0}, "cost must equal"),
        ({"elapsed_ms": 10.0}, "cost must equal"),
        ({"query_id": "extra"}, "missing spatial decision"),
    ],
)
def test_decision_mutations_fail(changes, message):
    args = single(generated())
    args[4][0] = updated(args[4][0], **changes)
    with pytest.raises(ValueError, match=message):
        summary(*args)


def test_trace_mutation_and_missing_duplicate_receipts_fail():
    args = single(generated())
    old = args[4][0]
    mutated = updated(old.regions[1], mask_digest="b" * 64)
    args[4][0] = updated(old, regions=(old.regions[0], mutated, old.regions[2]))
    with pytest.raises(ValueError, match="altered the V20"):
        summary(*args)
    args[4][0] = old
    for new in ([], [old, old]):
        with pytest.raises(ValueError, match="missing spatial decision"):
            summary(*args[:4], new, *args[5:])
    for comparisons in ([args[5][0]], args[5] + args[5]):
        with pytest.raises(ValueError, match="comparisons must uniquely cover"):
            summary(*args[:5], comparisons, args[6])


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"similar_different": False}, "similar-different control"),
        ({"identical_twin": True}, "identical-twin control"),
        ({"perspective_change": False}, "variation flags"),
        ({"candidate_native_min_side": 48}, "native ROI differs"),
        ({"case": "swapped_pattern_different"}, "manifest stratum"),
        ({"query_id": "extra"}, "uniquely cover all fresh"),
    ],
)
def test_fixture_condition_mismatch(changes, message):
    q = generated("v21_q", stratum="combined_similar_competitor")
    args = single(q)
    conditions = [condition(q, cid) for cid in ("target", "other")]
    conditions[1] = updated(conditions[1], **changes)
    with pytest.raises(ValueError, match=message):
        summary(*args, conditions)


@pytest.mark.parametrize(
    "change", [{"reference_partial": False}, {"reference_native_min_side": 60}]
)
def test_fixture_reference_metadata_must_be_shared_even_without_trace(change):
    q = generated(
        "v21_stop", stratum="combined_similar_competitor", reference_detector_roi=None
    )
    old = [decision(q, m, (), status="reference_unavailable") for m in METHODS]
    after = selection(old[3], [])
    conditions = [condition(q, cid) for cid in ("target", "other")]
    conditions[1] = updated(conditions[1], **change)
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match="common reference metadata"):
        summary([q], old, [], [], [after], [], labels, conditions)


def test_condition_coverage_and_no_guessing_from_stratum():
    q = generated("v21_q", stratum="combined_similar_competitor")
    args = single(q)
    conditions = [condition(q, cid) for cid in ("target", "other")]
    for invalid in ([], conditions[:1], conditions + conditions):
        with pytest.raises(ValueError, match="uniquely cover all fresh"):
            summary(*args, invalid)


def test_physical_has_no_truth_claims():
    q = manifest()
    args = single(q, physical=True)
    report = summary(*args)
    assert report["physical_identity_truth_available"] is False
    assert report["methods"]["v21_selective"]["physical"] is None
    assert report["cross_view_evidence"]["v21"]["same"]["availability_rate"] is None
    assert report["cross_view_evidence"]["v21"]["unlabelled"]["pairs"] == 2
    assert report["v21_protocol_checks"]["H3"]["passed"] is None


def oracle(pair, spatial_pair, **changes):
    return OracleSpatialPair(
        **(
            {
                key: value
                for key, value in pair.model_dump().items()
                if key.startswith("v20_")
            }
            | {
                key: value
                for key, value in spatial_pair.model_dump().items()
                if key not in {"baseline_preserved", "veto_applied"}
            }
            | {"v20_elapsed_ms": 0.4}
            | changes
        )
    )


def test_oracle_diagnostic_independent_selection_and_truth():
    q = generated("v21_q", stratum="combined_similar_competitor")
    args = single(q)
    conditions = [condition(q, cid) for cid in ("target", "other")]
    diagnostics = [oracle(p, s) for p, s in zip(args[2], args[5], strict=True)]
    report = summary(*args, conditions)
    extra = summary(*args, conditions, diagnostics)
    independent = extra.pop("oracle_diagnostic")
    # Each control stratum also receives the diagnostic.
    extra["control_strata"][q.control_stratum].pop("oracle_diagnostic")
    assert report == extra
    assert independent["selection_or_primary_metrics_affected"] is False
    assert independent["v21_pair_elapsed_ms"]["count"] == 2
    assert independent["cross_view_evidence"]["v20"]["comparable_pairs"] == 2
    diagnostics[0] = updated(diagnostics[0], truth="different")
    with pytest.raises(ValueError, match="oracle truth disagrees"):
        summary(*args, conditions, diagnostics)
    with pytest.raises(ValueError, match="oracle must uniquely cover"):
        summary(*args, conditions, diagnostics[:1])


@pytest.mark.parametrize("both_unavailable", [False, True])
def test_oracle_pair_requires_available_truth_masks(both_unavailable):
    q = generated("v21_q", stratum="combined_similar_competitor")
    args = single(q)
    # The detector still has an estimated foil mask, while its independent
    # generator mask is unavailable for both baseline and spatial diagnostics.
    for decisions in (args[1], args[4]):
        for index, row in enumerate(decisions):
            regions = tuple(
                (
                    region("other", "unavailable", truth=False, native_min_side=60)
                    if row.method == "oracle"
                    else updated(item, truth_available=False, iou=None)
                )
                if item.candidate_id == "other"
                else item
                for item in row.regions
            )
            decisions[index] = updated(row, regions=regions)
    conditions = [condition(q, cid) for cid in ("target", "other")]
    diagnostics = [oracle(p, s) for p, s in zip(args[2], args[5], strict=True)]
    if not both_unavailable:
        with pytest.raises(
            ValueError, match="oracle spatial evidence requires both oracle masks"
        ):
            summary(*args, conditions, diagnostics)
        return
    diagnostics[1] = updated(
        diagnostics[1],
        v20_status="unavailable",
        v20_shape_score=None,
        v20_appearance_score=None,
        v20_partial=False,
        v20_reason="invalid_or_missing_region",
        v21_status="unavailable",
        v21_shape_score=None,
        v21_appearance_score=None,
        v21_partial=False,
        v21_reason="invalid_or_missing_region",
    )
    report = summary(*args, conditions, diagnostics)
    evidence = report["oracle_diagnostic"]["cross_view_evidence"]
    for method in ("v20", "v21"):
        assert evidence[method]["different"]["status_counts"]["unavailable"] == 1


def test_cli_receipts_and_no_overwrite(tmp_path, capsys):
    q = generated("v21_q", stratum="combined_similar_competitor")
    data = single(q)
    conditions = [condition(q, cid) for cid in ("target", "other")]
    oracle_pairs = [oracle(p, s) for p, s in zip(data[2], data[5], strict=True)]
    args = ["--root", str(tmp_path)]
    for name, records in zip(
        (
            "queries",
            "decisions",
            "stability-pairs",
            "stability-costs",
            "spatial-decisions",
            "spatial-pairs",
            "labels",
            "fixture-pair-conditions",
            "oracle-spatial-pairs",
        ),
        (*data, conditions, oracle_pairs),
        strict=True,
    ):
        source = tmp_path / f"{name}.jsonl"
        source.write_text("\n".join(row.model_dump_json() for row in records) + "\n")
        args.extend([f"--{name}", str(source)])
    report = evaluate_spatial_evidence_study(*data, conditions, oracle_pairs)
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out) == report
    output = tmp_path / "report.json"
    assert main([*args, "--output", str(output)]) == 0
    assert json.loads(output.read_text()) == report
    assert main([*args, "--output", str(output)]) == 2
    assert "Cannot write" in capsys.readouterr().err
    (tmp_path / "spatial-pairs.jsonl").write_text("{}\n")
    assert main(args) == 2
    assert "Invalid spatial" in capsys.readouterr().err
