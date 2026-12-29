"""Independent V20 region lineage, partial evidence and retained-ID policy."""

import json
from hashlib import sha256

import pytest
from test_perception_foreground_roi import manifest
from test_perception_mask_study import generated, synthetic_label, updated

from venom_module_cooperation_lab.perception.partial_evidence_study import (
    METHODS,
    PairCost,
    PartialEvidencePair,
    PartialMaskDecision,
    PartialMaskRegion,
    evaluate_partial_evidence_study,
    main,
)


def region(cid, status="estimated", *, truth=True, attempt=False, **changes):
    estimate = status == "estimated"
    return PartialMaskRegion(
        **(
            {
                "candidate_id": cid,
                "status": status,
                "fallback_attempted": attempt,
                "fallback_work_pixels": 1024 if attempt else 0,
                "mask_digest": sha256((cid or "reference").encode()).hexdigest()
                if estimate
                else None,
                "truth_available": truth,
                "iou": 0.8 if estimate and truth else None,
                "native_min_side": 32,
            }
            | changes
        )
    )


def decision(q, method, regions, selected=None, *, context=False, **changes):
    attempts = tuple(r.candidate_id for r in regions if r.fallback_attempted)
    recovered = tuple(r.candidate_id for r in regions if r.recovered)
    return PartialMaskDecision(
        **(
            {
                "version": 1,
                "query_id": q.query_id,
                "method": method,
                "candidate_id": selected,
                "status": "supported" if selected else "insufficient_evidence",
                "elapsed_ms": 8.0,
                "fallback_attempts": len(attempts),
                "fallback_region_ids": attempts,
                "mask_recovered": len(recovered),
                "recovered_region_ids": recovered,
                "context_evaluated": context,
                "regions": regions,
            }
            | changes
        )
    )


def pair(q, cid, *, truth, baseline=None, **changes):
    if baseline is None:
        baseline_status = "unavailable"
    elif baseline >= 0.65:
        baseline_status = "consistent"
    else:
        baseline_status = "inconsistent"
    return PartialEvidencePair(
        **(
            {
                "version": 1,
                "query_id": q.query_id,
                "candidate_id": cid,
                "truth": truth,
                "v19_status": baseline_status,
                "v19_score": baseline,
                "v20_status": "consistent",
                "v20_shape_score": 0.8,
                "v20_appearance_score": 0.75,
                "v20_partial": True,
                "v20_reason": "compatible_foreground",
                "reference_partial_stability": None,
                "candidate_partial_stability": None,
                "local_supported": False,
                "context_supported": False,
                "baseline_preserved": False,
                "veto_applied": False,
            }
            | changes
        )
    )


def cost(q, **changes):
    return PairCost(
        **(
            {
                "query_id": q.query_id,
                "pairs": 2,
                "v19_charged_ms": 0.5,
                "v20_charged_ms": 1.0,
            }
            | changes
        )
    )


def cohort(q, before, after, *, old=None, local=None, selective=None):
    rows = [
        decision(q, "v19_local", before, old),
        decision(q, "v19_selective", before, old, context=old is not None),
        decision(q, "v20_local", after, local),
        decision(
            q,
            "v20_selective",
            after,
            selective,
            context=local is not None or old is not None,
        ),
    ]
    if q.data_kind == "synthetic":
        oracle = tuple(
            region(
                r.candidate_id,
                "estimated" if r.truth_available else "unavailable",
                truth=r.truth_available,
                iou=1.0 if r.truth_available else None,
            )
            for r in before
        )
        rows.append(decision(q, "oracle", oracle))
    return rows


def fixture(
    q, *, physical=False, prior=False, selected="target", veto=False, reference_iou=0.8
):
    others = (
        region("target", truth=not physical),
        region("other", truth=not physical, native_min_side=60),
    )
    if prior:
        before = (region(None, truth=not physical), *others)
        after = before
    else:
        before = (region(None, "unavailable", truth=not physical), *others)
        after = (
            region(
                None,
                attempt=True,
                truth=not physical,
                iou=None if physical else reference_iou,
            ),
            *others,
        )
    rows = cohort(
        q,
        before,
        after,
        old="target" if prior else None,
        local=selected,
        selective="target" if prior else None if veto else selected,
    )
    pairs = []
    for cid, truth in (("target", "same"), ("other", "different")):
        changes = {}
        if selected == cid and veto:
            changes = {
                "v20_status": "unavailable",
                "v20_shape_score": 0.55,
                "v20_reason": "inconclusive_pair",
            }
        pairs.append(
            pair(
                q,
                cid,
                truth=None if physical else truth,
                baseline=0.8 if prior else None,
                reference_partial_stability=None if prior else 0.8,
                local_supported=selected == cid,
                context_supported=selected == cid,
                baseline_preserved=prior and cid == "target",
                veto_applied=selected == cid and veto,
                **changes,
            )
        )
    return rows, pairs


def summary(queries, rows, pairs, costs, labels=None):
    return evaluate_partial_evidence_study(queries, rows, pairs, costs, labels)[
        "splits"
    ]["test"]


def test_new_recovery_small_roi_and_veto_counts():
    first = generated("good", stratum="small_roi")
    second = generated("bad", stratum="similar_object")
    rows, pairs = fixture(first)
    more, other = fixture(second, selected="other", veto=True, reference_iou=0.4)
    report = summary(
        [first, second],
        rows + more,
        pairs + other,
        [cost(first), cost(second)],
        [synthetic_label(first), synthetic_label(second)],
    )
    recovery = report["partial_recovery"]
    assert recovery["partial_attempts"] == 2
    assert recovery["qualifying_recovery_rate"] == 0.5
    assert recovery["newly_accepted_mask_precision"] == 0.5
    small = report["native_roi_recovery"]["24_to_47"]
    assert small["previously_unavailable_regions"] == 2
    assert small["qualifying_recoveries"] == 1
    assert small["newly_accepted_mask_precision"] == 0.5
    shape = report["cross_view_evidence"]
    assert shape["v19"]["same"]["availability_rate"] == 0.0
    assert shape["v20"]["same"]["availability_rate"] == 1.0
    assert shape["v20"]["different"]["availability_rate"] == 0.5
    assert shape["v20"]["measured_shape_scores"] == 4
    assert shape["v20"]["false_consistency_rate_different_comparable"] == 1.0
    assert shape["paired_same"]["newly_comparable"] == 2
    assert shape["observed_border_touch_partial"]["v20"]["pairs"] == 4
    assert shape["selective_gate"]["new_ids_accepted"] == 1
    assert shape["selective_gate"]["new_ids_vetoed"] == 1
    assert shape["selective_gate"]["different_context_candidates_vetoed"] == 1
    assert report["methods"]["v20_selective"]["synthetic"]["correct"] == 1
    assert report["pair_comparison_cost"]["pairs"] == 4
    assert (
        report["control_strata"]["small_roi"]["partial_recovery"][
            "qualifying_recoveries"
        ]
        == 1
    )


def test_prior_acceptance_survives_evidence_and_raw_context_disagreement():
    q = generated()
    rows, pairs = fixture(q, prior=True)
    rows[3] = updated(rows[3], context_evaluated=True)
    pairs[0] = updated(
        pairs[0],
        context_supported=False,
        v20_status="inconsistent",
        v20_reason="appearance_conflict",
        v20_appearance_score=0.2,
    )
    result = summary([q], rows, pairs, [cost(q)], [synthetic_label(q)])
    gate = result["cross_view_evidence"]["selective_gate"]
    assert gate["prior_ids_preserved"] == 1
    assert gate["prior_ids_with_raw_context_disagreement"] == 1
    assert gate["prior_ids_with_evidence_disagreement"] == 1
    assert result["methods"]["v20_selective"]["synthetic"]["lost_to_baseline"] == 0
    assert gate["new_ids_accepted"] == 0


def test_physical_has_no_truth_based_metrics():
    q = manifest()
    rows, pairs = fixture(q, physical=True)
    result = summary([q], rows, pairs, [cost(q)])
    assert result["methods"]["v20_selective"]["physical"] is None
    assert result["partial_recovery"]["qualifying_recovery_rate"] is None
    assert result["native_roi_recovery"]["24_to_47"]["qualifying_recoveries"] is None
    assert (
        result["cross_view_evidence"]["v20"][
            "evidence_classification_accuracy_comparable"
        ]
        is None
    )
    assert (
        result["cross_view_evidence"]["selective_gate"][
            "correct_context_candidates_vetoed"
        ]
        is None
    )
    assert "oracle" not in result["methods"]


@pytest.mark.parametrize("truth", ["absent", "ambiguous", "undetected"])
def test_ambiguous_and_absent_and_undetected_labels(truth):
    q = generated()
    rows, pairs = fixture(q, selected=None)
    label = synthetic_label(q, "present" if truth == "undetected" else truth)
    if truth == "undetected":
        label = updated(label, target_candidate_id=None)
    value = "different" if truth == "absent" else "ambiguous"
    pairs = [updated(p, truth=value) for p in pairs]
    report = summary([q], rows, pairs, [cost(q)], [label])
    shape = report["cross_view_evidence"]["v20"]
    assert shape["same"]["pairs"] == 0
    assert shape["different"]["pairs"] == (2 if truth == "absent" else 0)
    assert shape["ambiguous_truth_pairs"] == (0 if truth == "absent" else 2)


@pytest.mark.parametrize(
    "changes",
    [
        {"v19_score": 0.8},
        {"v19_score": 0.5, "v19_status": "consistent"},
        {"v20_shape_score": None},
        {
            "v20_shape_score": None,
            "v20_appearance_score": None,
            "v20_status": "unavailable",
        },
        {"v20_shape_score": 0.62, "v20_partial": False},
        {
            "v20_shape_score": 0.3,
            "v20_partial": False,
            "v20_appearance_score": 0.2,
            "v20_status": "inconsistent",
            "v20_reason": "shape_conflict",
        },
        {
            "v20_appearance_score": 0.35,
            "v20_status": "inconsistent",
            "v20_reason": "appearance_conflict",
        },
        {"v20_status": "unavailable"},
        {"v20_reason": "invalid_or_missing_region"},
        {"v20_appearance_score": 1.01},
    ],
)
def test_invalid_pair_status_reason_and_scores(changes):
    q = generated()
    with pytest.raises(ValueError):
        pair(q, "target", truth="same", **changes)


@pytest.mark.parametrize(
    "changes",
    [
        {"v19_score": 0.5, "v19_status": "inconsistent"},
        {
            "v20_shape_score": None,
            "v20_appearance_score": None,
            "v20_partial": False,
            "v20_status": "unavailable",
            "v20_reason": "invalid_or_missing_region",
        },
        {"v20_shape_score": 0.62},
        {"v20_shape_score": 0.65, "v20_partial": False},
        {
            "v20_shape_score": 0.39,
            "v20_partial": False,
            "v20_status": "inconsistent",
            "v20_reason": "shape_conflict",
        },
        {
            "v20_appearance_score": 0.34,
            "v20_status": "inconsistent",
            "v20_reason": "appearance_conflict",
        },
        {
            "v20_shape_score": 0.9,
            "v20_status": "unavailable",
            "v20_reason": "weak_foreground_evidence",
        },
        {
            "v20_shape_score": 0.59,
            "v20_status": "unavailable",
            "v20_reason": "inconclusive_pair",
        },
    ],
)
def test_valid_pair_threshold_boundaries(changes):
    assert pair(generated(), "target", truth="same", **changes).candidate_id == "target"


@pytest.mark.parametrize(
    ("index", "changes", "message"),
    [
        (0, {"truth": "different"}, "independent identity"),
        (0, {"query_id": "missing"}, "outside manifest"),
        (0, {"candidate_id": "missing"}, "cover the processed"),
        (0, {"reference_partial_stability": 0.75}, "differs between"),
        (0, {"candidate_partial_stability": 0.75}, "accounted partial attempt"),
        (0, {"v19_score": 0.8, "v19_status": "consistent"}, "mask in both views"),
        (0, {"local_supported": False}, "raw local decision"),
        (1, {"context_supported": True}, "unique local proposal"),
        (0, {"context_supported": False}, "gated full-context support"),
        (0, {"baseline_preserved": True}, "prior accepted"),
        (0, {"veto_applied": True}, "frozen policy"),
    ],
)
def test_cross_record_pair_invariants(index, changes, message):
    q = generated()
    rows, pairs = fixture(q)
    pairs[index] = updated(pairs[index], **changes)
    costs = [cost(q)]
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match=message):
        summary([q], rows, pairs, costs, labels)


@pytest.mark.parametrize("score", [None, 0.71])
def test_recovery_requires_stability(score):
    q = generated()
    rows, pairs = fixture(q)
    pairs = [updated(p, reference_partial_stability=score) for p in pairs]
    costs = [cost(q)]
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match="stable perturbation agreement"):
        summary([q], rows, pairs, costs, labels)


@pytest.mark.parametrize("side", [None, 23])
def test_recovery_needs_native_resolution(side):
    q = generated()
    regions = (
        region(None, attempt=True, native_min_side=side),
        region("target"),
        region("other"),
    )
    with pytest.raises(ValueError, match="24 native pixels"):
        decision(q, "v20_local", regions)


@pytest.mark.parametrize(
    ("size", "bucket"),
    [
        (None, "unknown"),
        (20, "below_24"),
        (24, "24_to_47"),
        (47, "24_to_47"),
        (48, "at_least_48"),
    ],
)
def test_native_size_denominator_without_attempt(size, bucket):
    q = generated()
    regions = (
        region(None, "unavailable", native_min_side=size),
        region("target"),
        region("other"),
    )
    rows = cohort(q, regions, regions)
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
    result = summary([q], rows, pairs, [cost(q)], [synthetic_label(q)])
    assert result["native_roi_recovery"][bucket]["previously_unavailable_regions"] == 1


@pytest.mark.parametrize(
    ("index", "old_side", "new_side"),
    [(0, 20, 32), (2, 60, 32), (2, 60, None)],
)
def test_known_native_size_must_agree_across_stages(index, old_side, new_side):
    q = generated()
    rows, pairs = fixture(q)
    before, after = list(rows[0].regions), list(rows[2].regions)
    before[index] = updated(before[index], native_min_side=old_side)
    after[index] = updated(after[index], native_min_side=new_side)
    rows = cohort(q, tuple(before), tuple(after), local="target", selective="target")
    costs = [cost(q)]
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match="known native ROI side"):
        summary([q], rows, pairs, costs, labels)


def test_missing_baseline_native_size_can_be_supplemented():
    q = generated()
    rows, pairs = fixture(q)
    before = (updated(rows[0].regions[0], native_min_side=None), *rows[0].regions[1:])
    rows = cohort(q, before, rows[2].regions, local="target", selective="target")
    result = summary([q], rows, pairs, [cost(q)], [synthetic_label(q)])
    small = result["native_roi_recovery"]["24_to_47"]
    assert small["previously_unavailable_regions"] == 1


def test_incomplete_cost_and_pair_cohorts():
    q = generated()
    rows, pairs = fixture(q)
    labels = [synthetic_label(q)]
    valid_costs = [cost(q)]
    for bad_pairs in ([pairs[0]], [pairs[0], pairs[0]]):
        with pytest.raises(ValueError, match="pair.*cover"):
            summary([q], rows, bad_pairs, valid_costs, labels)
    for costs in ([], [cost(q, pairs=1)]):
        with pytest.raises(ValueError, match="pair costs must cover"):
            summary([q], rows, pairs, costs, labels)
    for costs in ([cost(q), cost(q)], [cost(q, query_id="missing")]):
        with pytest.raises(ValueError, match="out-of-manifest pair cost"):
            summary([q], rows, pairs, costs, labels)
    excessive_costs = [cost(q, v20_charged_ms=9.0)]
    with pytest.raises(ValueError, match="exceeds end-to-end"):
        summary([q], rows, pairs, excessive_costs, labels)


def test_identical_baseline_masks_need_exact_agreement():
    q = generated()
    same = region(None).mask_digest
    regions = (region(None), region("target", mask_digest=same), region("other"))
    rows = cohort(q, regions, regions)
    pairs = [
        pair(q, "target", truth="same", baseline=0.999),
        pair(q, "other", truth="different", baseline=0.8),
    ]
    labels = [synthetic_label(q)]
    costs = [cost(q)]
    with pytest.raises(ValueError, match="identical comparable V19"):
        summary([q], rows, pairs, costs, labels)
    pairs[0] = updated(pairs[0], v19_score=1.0)
    assert (
        summary([q], rows, pairs, costs, labels)["cross_view_evidence"]["v19"][
            "comparable_pairs"
        ]
        == 2
    )


def test_early_stop_and_stale_status():
    q = generated(candidates=())
    labels = [synthetic_label(q, "absent")]
    rows = [decision(q, method, (), status="candidate_missing") for method in METHODS]
    report = summary([q], rows, [], [], labels)
    assert report["pair_comparison_cost"]["processed_queries"] == 0
    assert report["cross_view_evidence"]["v20"]["pairs"] == 0
    assert report["partial_stability"]["measured_regions"] == 0
    rows[-1] = updated(rows[-1], status="reference_unavailable")
    with pytest.raises(ValueError, match="early detector stop"):
        summary([q], rows, [], [], labels)


def test_lineage_and_policy_mutations():
    q = generated()
    rows, pairs = fixture(q)
    labels = [synthetic_label(q)]
    costs = [cost(q)]
    changed = (
        rows[2].regions[0],
        region("target", mask_digest="b" * 64),
        rows[2].regions[2],
    )
    altered = [
        *rows[:2],
        decision(q, "v20_local", changed, "target"),
        decision(q, "v20_selective", changed, "target", context=True),
        rows[-1],
    ]
    with pytest.raises(ValueError, match="must preserve"):
        summary([q], altered, pairs, costs, labels)
    altered = [*rows[:2], rows[2], updated(rows[3], regions=changed), rows[-1]]
    with pytest.raises(ValueError, match="same mask trace"):
        summary([q], altered, pairs, costs, labels)
    empty = [
        decision(q, method, (), status="reference_unavailable")
        for method in METHODS[:2]
    ]
    with pytest.raises(ValueError, match="same detector regions"):
        summary([q], empty + rows[2:], pairs, costs, labels)
    wrong = (region(None, "unavailable", truth=False), *rows[-1].regions[1:])
    altered_oracle = [*rows[:-1], decision(q, "oracle", wrong)]
    with pytest.raises(ValueError, match="same declared mask cohort"):
        summary([q], altered_oracle, pairs, costs, labels)

    old_rows, old_pairs = fixture(q, prior=True)
    old_rows[3] = updated(
        old_rows[3], candidate_id=None, status="insufficient_evidence"
    )
    with pytest.raises(ValueError, match="retain prior ID"):
        summary([q], old_rows, old_pairs, costs, labels)
    old_rows[2] = updated(old_rows[2], candidate_id="other")
    with pytest.raises(ValueError, match="preserve local selection"):
        summary([q], old_rows, old_pairs, costs, labels)


def test_veto_and_context_cannot_change_status_without_support():
    q = generated()
    labels = [synthetic_label(q)]
    costs = [cost(q)]
    rows, pairs = fixture(q, selected="other", veto=True)
    rows[3] = updated(rows[3], status="reference_unavailable")
    with pytest.raises(ValueError, match="evidence veto must result"):
        summary([q], rows, pairs, costs, labels)
    rows, pairs = fixture(q, selected=None)
    rows[3] = updated(rows[3], context_evaluated=True)
    with pytest.raises(ValueError, match="context receipt"):
        summary([q], rows, pairs, costs, labels)
    rows[3] = updated(rows[3], context_evaluated=False, status="reference_unavailable")
    with pytest.raises(ValueError, match="skipped context"):
        summary([q], rows, pairs, costs, labels)


def test_cli_validates_and_preserves_receipt(tmp_path, capsys):
    q = generated()
    rows, pairs = fixture(q)
    labels = [synthetic_label(q)]
    costs = [cost(q)]
    for name, records in (
        ("queries", [q]),
        ("decisions", rows),
        ("labels", labels),
        ("pairs", pairs),
        ("costs", costs),
    ):
        (tmp_path / f"{name}.jsonl").write_text(
            "\n".join(record.model_dump_json() for record in records) + "\n",
            encoding="utf-8",
        )
    args = [
        "--root",
        str(tmp_path),
        "--queries",
        str(tmp_path / "queries.jsonl"),
        "--decisions",
        str(tmp_path / "decisions.jsonl"),
        "--labels",
        str(tmp_path / "labels.jsonl"),
        "--stability-pairs",
        str(tmp_path / "pairs.jsonl"),
        "--stability-costs",
        str(tmp_path / "costs.jsonl"),
    ]
    assert main(args) == 0
    expected = evaluate_partial_evidence_study([q], rows, pairs, costs, labels)
    assert json.loads(capsys.readouterr().out) == expected
    output = tmp_path / "report.json"
    assert main([*args, "--output", str(output)]) == 0
    assert json.loads(output.read_text()) == expected
    assert main([*args, "--output", str(output)]) == 2
    assert "Cannot write" in capsys.readouterr().err
    (tmp_path / "costs.jsonl").write_text("{}\n", encoding="utf-8")
    assert main(args) == 2
    assert "Invalid partial" in capsys.readouterr().err
    assert json.loads(output.read_text()) == expected
