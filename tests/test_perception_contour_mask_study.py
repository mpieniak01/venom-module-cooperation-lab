"""Independent V19 mask and shape evidence, denominators and veto policy."""

import json
from hashlib import sha256

import pytest
from test_perception_adaptive_mask_study import region as adaptive_region
from test_perception_foreground_roi import manifest
from test_perception_mask_study import generated, synthetic_label, updated

from venom_module_cooperation_lab.perception.contour_mask_study import (
    METHODS,
    ContourMaskDecision,
    StabilityPair,
    evaluate_contour_mask_study,
    main,
)


def region(cid, status="estimated", **changes):
    if status == "estimated":
        changes.setdefault(
            "mask_digest", sha256((cid or "reference").encode()).hexdigest()
        )
    return adaptive_region(cid, status, **changes)


def stage(q, method, regions, selected=None, *, context=False, **changes):
    attempts = tuple(r.candidate_id for r in regions if r.fallback_attempted)
    recovered = tuple(r.candidate_id for r in regions if r.recovered)
    return ContourMaskDecision(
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


def pair(q, cid, *, truth, before=None, after=None, **changes):
    def status(score):
        if score is None:
            return "unavailable"
        return "consistent" if score >= 0.65 else "inconsistent"

    return StabilityPair(
        **(
            {
                "version": 1,
                "query_id": q.query_id,
                "candidate_id": cid,
                "truth": truth,
                "v18_status": status(before),
                "v18_score": before,
                "v19_status": status(after),
                "v19_score": after,
                "reference_contour_stability": None,
                "candidate_contour_stability": None,
                "context_supported": False,
                "veto_applied": False,
            }
            | changes
        )
    )


def cohort(q, *, previous=None, contour=None, old=None, new=None, veto=False):
    if previous is None:
        previous = tuple(
            region(cid, truth=q.data_kind == "synthetic")
            for cid in (None, "target", "other")
        )
    if contour is None:
        contour = previous
    rows = [
        stage(q, "v18_local", previous, old),
        stage(q, "v18_selective", previous, old, context=old is not None),
        stage(q, "v19_local", contour, new),
        stage(
            q, "v19_selective", contour, None if veto else new, context=new is not None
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
            for r in previous
        )
        rows.append(stage(q, "oracle", oracle))
    return rows


def recovered_fixture(
    q,
    *,
    selected="target",
    veto=False,
    reference_iou=0.8,
    physical=False,
    ambiguous=False,
    absent=False,
):
    rest = (region("target", truth=not physical), region("other", truth=not physical))
    before = (region(None, "unavailable", truth=not physical), *rest)
    after = (
        region(
            None,
            attempt=True,
            truth=not physical,
            iou=None if physical else reference_iou,
        ),
        *rest,
    )
    rows = cohort(q, previous=before, contour=after, new=selected, veto=veto)
    truths = (
        (None, None)
        if physical
        else ("ambiguous", "ambiguous")
        if ambiguous
        else ("different", "different")
        if absent
        else ("same", "different")
    )
    pairs = [
        pair(
            q,
            cid,
            truth=truth,
            after=score,
            reference_contour_stability=0.8,
            context_supported=selected == cid,
            veto_applied=selected == cid and veto,
        )
        for cid, truth, score in zip(
            ("target", "other"),
            truths,
            (0.8, 0.4),
            strict=True,
        )
    ]
    return rows, pairs


def summary(q, rows, pairs, labels=None):
    return evaluate_contour_mask_study(q, rows, pairs, labels)["splits"]["test"]


def test_recovery_and_stability_denominators():
    good = generated("good", stratum="irregular")
    bad = generated("bad", stratum="cross_view")
    rows, pairs = recovered_fixture(good)
    more, other = recovered_fixture(bad, selected="other", veto=True, reference_iou=0.3)
    report = summary(
        [good, bad],
        rows + more,
        pairs + other,
        [synthetic_label(good), synthetic_label(bad)],
    )
    recovery = report["contour_recovery"]
    assert recovery["contour_attempts"] == 2
    assert recovery["qualifying_recovery_rate"] == 0.5
    assert recovery["newly_accepted_mask_precision"] == 0.5
    assert report["contour_stability"]["measured_regions"] == 2
    shape = report["cross_view_stability"]
    assert shape["v18"]["same"]["availability_rate"] == 0.0
    assert shape["v18"]["same"]["consistency_rate_comparable"] is None
    assert shape["v19"]["same"]["availability_rate"] == 1.0
    assert shape["v19"]["same"]["consistency_rate_comparable"] == 1.0
    assert shape["v19"]["false_consistency_rate_different_comparable"] == 0.0
    assert shape["v19"]["shape_classification_accuracy_comparable"] == 1.0
    assert shape["paired_same"]["newly_comparable"] == 2
    assert shape["shape_veto"] == {
        "full_context_accepted": 2,
        "vetoed_new_proposals": 1,
        "correct_context_candidates_vetoed": 0,
        "different_context_candidates_vetoed": 1,
        "ambiguous_or_unlabelled_candidates_vetoed": 0,
    }
    assert report["methods"]["v19_selective"]["synthetic"]["correct"] == 1
    assert report["methods"]["v19_selective"]["synthetic"]["false_selections"] == 0
    assert (
        report["paired_selective_identity_comparison"]["synthetic"][
            "introduced_false_selections"
        ]
        == 0
    )
    assert (
        report["control_strata"]["irregular"]["contour_recovery"][
            "qualifying_recoveries"
        ]
        == 1
    )


@pytest.mark.parametrize("truth", ["ambiguous", "absent", "undetected"])
def test_only_known_identity_pairs_are_scored(truth):
    q = generated()
    rows, pairs = recovered_fixture(
        q, selected=None, ambiguous=truth != "absent", absent=truth == "absent"
    )
    truth_row = synthetic_label(q, "present" if truth == "undetected" else truth)
    if truth == "undetected":
        truth_row = updated(truth_row, target_candidate_id=None)
    shape = summary([q], rows, pairs, [truth_row])["cross_view_stability"]["v19"]
    assert shape["same"]["pairs"] == 0
    assert shape["same"]["availability_rate"] is None
    if truth == "absent":
        assert shape["different"]["pairs"] == 2
        assert shape["false_consistency_rate_different_comparable"] == 0.5
    else:
        assert shape["ambiguous_truth_pairs"] == 2
        assert shape["shape_classification_accuracy_comparable"] is None


def test_physical_diagnostics_have_no_mask_or_pair_accuracy():
    q = manifest()
    rows, pairs = recovered_fixture(q, physical=True)
    report = summary([q], rows, pairs)
    shape = report["cross_view_stability"]
    assert shape["v19"]["comparable_pairs"] == 2
    assert shape["v19"]["unlabelled_pairs"] == 2
    assert shape["v19"]["shape_classification_accuracy_comparable"] is None
    assert shape["shape_veto"]["correct_context_candidates_vetoed"] is None
    assert report["contour_recovery"]["newly_accepted_masks_without_truth"] == 1
    assert report["contour_recovery"]["qualifying_recovery_rate"] is None
    assert report["methods"]["v19_selective"]["physical"] is None
    assert "oracle" not in report["methods"]


def test_existing_context_selection_survives_inconsistency():
    q = generated()
    rows = cohort(q, old="target", new="target")
    pairs = [
        pair(q, "target", truth="same", before=0.4, after=0.4, context_supported=True),
        pair(q, "other", truth="different", before=0.8, after=0.8),
    ]
    report = summary([q], rows, pairs, [synthetic_label(q)])
    assert report["methods"]["v19_selective"]["synthetic"]["correct"] == 1
    assert report["cross_view_stability"]["shape_veto"]["vetoed_new_proposals"] == 0
    assert (
        report["cross_view_stability"]["paired_all"]["paired_score_delta"]["p50"] == 0.0
    )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"v19_status": "unavailable"}, "threshold"),
        ({"v18_status": "consistent"}, "threshold"),
        ({"v19_score": -0.5}, "greater than"),
        ({"v19_score": 1.5}, "less than"),
        ({"veto_applied": True}, "explicit inconsistency"),
        ({"context_supported": True, "veto_applied": True}, "explicit inconsistency"),
    ],
)
def test_pair_record_contract(changes, message):
    q = generated()
    valid = pair(q, "target", truth="same", after=0.8)
    with pytest.raises(ValueError, match=message):
        updated(valid, **changes)


@pytest.mark.parametrize(
    ("index", "changes", "message"),
    [
        (0, {"truth": "different"}, "independent identity"),
        (0, {"query_id": "missing"}, "outside manifest"),
        (0, {"candidate_id": "missing"}, "cover the processed"),
        (0, {"reference_contour_stability": 0.9}, "differs between"),
        (0, {"candidate_contour_stability": 0.8}, "accounted contour attempt"),
        (0, {"v18_score": 0.8, "v18_status": "consistent"}, "mask in both views"),
        (0, {"context_supported": False}, "reproduce the full-context result"),
        (1, {"context_supported": True}, "unique local proposal"),
    ],
)
def test_pair_cohort_contract(index, changes, message):
    q = generated()
    rows, pairs = recovered_fixture(q)
    pairs[index] = updated(pairs[index], **changes)
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match=message):
        summary([q], rows, pairs, labels)


@pytest.mark.parametrize("score", [None, 0.5])
def test_accepted_contour_requires_perturbation_stability(score):
    q = generated()
    rows, pairs = recovered_fixture(q)
    pairs = [updated(p, reference_contour_stability=score) for p in pairs]
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match="stable perturbation agreement"):
        summary([q], rows, pairs, labels)


def test_pairs_cannot_duplicate_omit_or_skip_required_veto():
    q = generated()
    rows, pairs = recovered_fixture(q, selected="other", veto=True)
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match="cover the processed"):
        summary([q], rows, [pairs[0]], labels)
    with pytest.raises(ValueError, match="cover the processed"):
        summary([q], rows, [pairs[0], pairs[0]], labels)
    pairs[1] = updated(pairs[1], veto_applied=False)
    with pytest.raises(ValueError, match="frozen policy"):
        summary([q], rows, pairs, labels)


@pytest.mark.parametrize("inexact_score", [0.8, 0.999999])
def test_identical_masks_require_exact_comparable_agreement(inexact_score):
    q = generated()
    same_mask = region(None).mask_digest
    masks = (region(None), region("target", mask_digest=same_mask), region("other"))
    rows = cohort(q, previous=masks)
    labels = [synthetic_label(q)]
    pairs = [
        pair(q, "target", truth="same", before=inexact_score, after=inexact_score),
        pair(q, "other", truth="different", before=0.4, after=0.4),
    ]
    with pytest.raises(ValueError, match="identical comparable masks"):
        summary([q], rows, pairs, labels)
    pairs[0] = pair(q, "target", truth="same", before=1.0, after=1.0)
    assert (
        summary([q], rows, pairs, labels)["cross_view_stability"]["v19"]["same"][
            "consistency_rate_comparable"
        ]
        == 1.0
    )
    pairs[0] = pair(q, "target", truth="same")
    assert (
        summary([q], rows, pairs, labels)["cross_view_stability"]["v19"]["same"][
            "availability_rate"
        ]
        == 0.0
    )


def test_shape_veto_requires_insufficient_evidence_status():
    q = generated()
    rows, pairs = recovered_fixture(q, selected="other", veto=True)
    rows[3] = updated(rows[3], status="reference_unavailable")
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match="shape veto must result"):
        summary([q], rows, pairs, labels)


def test_unchanged_pair_masks_keep_shape_comparison_and_baseline_selection():
    q = generated()
    rows = cohort(q, old="target", new="target")
    labels = [synthetic_label(q)]
    pairs = [
        pair(q, "target", truth="same", before=0.8, after=0.7, context_supported=True),
        pair(q, "other", truth="different", before=0.4, after=0.4),
    ]
    with pytest.raises(ValueError, match="preserve shape comparison"):
        summary([q], rows, pairs, labels)
    altered = cohort(q, old="target", new="other")
    with pytest.raises(ValueError, match="preserve local selection"):
        summary([q], altered, pairs, labels)
    altered = cohort(q, old="target", new="target", veto=True)
    with pytest.raises(ValueError, match="preserve the full-context selection"):
        summary([q], altered, pairs, labels)


@pytest.mark.parametrize(
    ("cid", "replacement", "message"),
    [
        ("target", region("target", mask_digest="b" * 64), "must preserve"),
        ("target", region("target", attempt=True), "must preserve"),
        ("target", region("target", "ambiguous"), "must preserve"),
        (None, region(None), "without a contour attempt"),
        (None, region(None, attempt=True, truth=False), "truth availability"),
    ],
)
def test_v18_lineage_is_preserved(cid, replacement, message):
    q = generated()
    rows, pairs = recovered_fixture(q)
    regions = tuple(
        replacement if r.candidate_id == cid else r for r in rows[2].regions
    )
    altered = [
        *rows[:2],
        stage(q, "v19_local", regions),
        stage(q, "v19_selective", regions),
        rows[-1],
    ]
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match=message):
        summary([q], altered, pairs, labels)


def test_incomplete_oracle_and_detector_trace():
    q = generated()
    rows, pairs = recovered_fixture(q)
    labels = [synthetic_label(q)]
    wrong_oracle = stage(
        q, "oracle", (region(None, "unavailable", truth=False), *rows[-1].regions[1:])
    )
    with pytest.raises(ValueError, match="same declared mask cohort"):
        summary([q], [*rows[:-1], wrong_oracle], pairs, labels)
    early = updated(stage(q, "v18_local", ()), status="reference_unavailable")
    early_choice = updated(early, method="v18_selective")
    with pytest.raises(ValueError, match="same detector regions"):
        summary([q], [early, early_choice, *rows[2:]], pairs, labels)


def test_early_stop_has_no_shape_pairs():
    q = generated(candidates=())
    labels = [synthetic_label(q, "absent")]
    rows = [stage(q, method, (), status="candidate_missing") for method in METHODS]
    result = summary([q], rows, [], labels)
    assert result["cross_view_stability"]["v19"]["pairs"] == 0
    assert result["contour_stability"]["mean_score"] is None
    wrong = updated(rows[-1], status="reference_unavailable")
    with pytest.raises(ValueError, match="early detector stop"):
        summary([q], [*rows[:-1], wrong], [], labels)


def test_cli_accepts_metadata_rejects_bad_record_and_preserves_output(tmp_path, capsys):
    q = generated()
    rows, pairs = recovered_fixture(q)
    labels = [synthetic_label(q)]
    for name, records in (
        ("queries", [q]),
        ("decisions", rows),
        ("labels", labels),
        ("pairs", pairs),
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
    ]
    assert main(args) == 0
    expected = evaluate_contour_mask_study([q], rows, pairs, labels)
    assert json.loads(capsys.readouterr().out) == expected
    output = tmp_path / "report.json"
    assert main([*args, "--output", str(output)]) == 0
    assert json.loads(output.read_text()) == expected
    assert main([*args, "--output", str(output)]) == 2
    assert "Cannot write" in capsys.readouterr().err
    (tmp_path / "pairs.jsonl").write_text("{}\n", encoding="utf-8")
    assert main(args) == 2
    assert "Invalid contour" in capsys.readouterr().err
    assert json.loads(output.read_text()) == expected
