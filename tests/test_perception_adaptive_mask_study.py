"""Paired V18 validation, calibrated mask quality and attribution."""

import json

import pytest
from test_perception_foreground_roi import manifest
from test_perception_mask_study import generated, synthetic_label, updated
from test_perception_paired_roi import label

from venom_module_cooperation_lab.perception.adaptive_mask_study import (
    AdaptiveMaskDecision,
    AdaptiveMaskRegion,
    evaluate_adaptive_mask_study,
    main,
)


def region(cid, status="estimated", *, truth=True, attempt=False, **changes):
    estimate = status == "estimated"
    return AdaptiveMaskRegion(
        **(
            {
                "candidate_id": cid,
                "status": status,
                "fallback_attempted": attempt,
                "fallback_work_pixels": 1024 if attempt else 0,
                "mask_digest": "a" * 64 if estimate else None,
                "truth_available": truth,
                "iou": 0.75 if estimate and truth else None,
            }
            | changes
        )
    )


def stage(q, method, regions, selected=None, *, context=False, **changes):
    attempts = tuple(r.candidate_id for r in regions if r.fallback_attempted)
    recovered = tuple(r.candidate_id for r in regions if r.recovered)
    return AdaptiveMaskDecision(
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


def cohort(q, *, previous=None, adaptive=None, old=None, new=None, veto=False):
    if previous is None:
        previous = tuple(
            region(cid, truth=q.data_kind == "synthetic")
            for cid in (None, "target", "other")
        )
    if adaptive is None:
        adaptive = previous
    rows = [
        stage(q, "v17_local", previous, old),
        stage(q, "v17_selective", previous, old, context=old is not None),
        stage(q, "v18_local", adaptive, new),
        stage(
            q, "v18_selective", adaptive, None if veto else new, context=new is not None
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


def summary(queries, rows, labels=None):
    return evaluate_adaptive_mask_study(queries, rows, labels)["splits"]["test"]


def test_recovery_denominators_precision_and_identity():
    good = generated("good", stratum="same")
    bad = generated("bad", stratum="shared_background")
    known = (region("target"), region("other", attempt=True))
    previous = (region(None, "unavailable"), *known)
    unchanged = (region("target"), region("other"))
    recovered = (region(None, attempt=True), *unchanged)
    bad_recovery = (region(None, attempt=True, iou=0.1), *unchanged)
    rows = cohort(good, previous=previous, adaptive=recovered, new="target")
    rows += cohort(
        bad, previous=previous, adaptive=bad_recovery, new="other", veto=True
    )
    report = summary(
        [good, bad], rows, [synthetic_label(good), synthetic_label(bad, "absent")]
    )
    recoveries = report["adaptive_recovery"]
    assert recoveries["adaptive_attempts"] == 2
    assert recoveries["qualifying_recovery_rate"] == 0.5
    assert recoveries["newly_accepted_mask_precision"] == 0.5
    assert recoveries["newly_accepted_mask_iou"]["p50"] == pytest.approx(0.425)
    before = report["methods"]["v17_selective"]
    after = report["methods"]["v18_selective"]
    assert before["mask_quality"]["fallback_attempts"] == 2
    assert after["mask_quality"]["fallback_attempts"] == 2
    assert after["mask_quality"]["qualifying_coverage"] == pytest.approx(5 / 6)
    assert after["synthetic"]["gained_over_baseline"] == 1
    assert after["synthetic"]["false_selections"] == 0
    assert report["v18_context_comparison"]["synthetic"]["false_selections_vetoed"] == 1


def test_unknown_truth_and_attempted_coverage():
    q = generated()
    previous = (
        region(None, "unavailable"),
        region("target", "unavailable"),
        region("other", "unavailable", truth=False),
    )
    adaptive = (
        region(None, attempt=True, iou=0.5),
        previous[1],
        region("other", truth=False, attempt=True),
    )
    report = summary(
        [q], cohort(q, previous=previous, adaptive=adaptive), [synthetic_label(q)]
    )
    recovery = report["adaptive_recovery"]
    assert recovery["previously_unavailable_regions"] == 3
    assert recovery["qualifying_recovery_rate"] == 0.5
    assert recovery["qualifying_recovery_rate_attempted"] == 1
    assert recovery["newly_accepted_masks_without_truth"] == 1
    assert recovery["newly_accepted_mask_precision"] == 1


def test_new_false_selection_is_counted_even_if_another_is_removed():
    p, n = generated("p"), generated("n")
    rows = cohort(p, old="other", new="target") + cohort(n, new="target")
    report = summary([p, n], rows, [synthetic_label(p), synthetic_label(n, "absent")])
    comparison = report["paired_selective_identity_comparison"]["synthetic"]
    assert comparison == {
        "introduced_false_selections": 1,
        "introduced_false_selection_query_ids": ["n"],
        "removed_false_selections": 1,
        "removed_false_selection_query_ids": ["p"],
    }


@pytest.mark.parametrize("independent", [False, True])
def test_physical_mask_truth_unavailable(independent):
    q = manifest()
    rows = cohort(q, new="target")
    report = summary([q], rows, [label(q)] if independent else None)
    method = report["methods"]["v18_selective"]
    assert method["mask_quality"]["available_masks"] == 3
    assert method["mask_quality"]["qualifying_coverage"] is None
    assert method["mask_quality"]["iou"] is None
    assert method["mask_quality"]["qualifying_precision"] is None
    assert report["adaptive_recovery"]["newly_accepted_mask_precision"] is None
    assert report["physical_identity_truth_available"] == independent
    assert (method["physical"] is not None) == independent
    assert "oracle" not in report["methods"]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"mask_digest": None}, "mask digest"),
        ({"mask_digest": "wrong"}, "pattern"),
        ({"fallback_work_pixels": 20}, "agree"),
        ({"fallback_attempted": True}, "agree"),
        ({"fallback_work_pixels": 147457}, "less than"),
        ({"truth_available": False}, "independent mask truth"),
        ({"iou": None}, "independent mask truth"),
        ({"iou": 1.1}, "less than"),
    ],
)
def test_region_contract(changes, message):
    valid = region(None)
    with pytest.raises(ValueError, match=message):
        updated(valid, **changes)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"fallback_attempts": 1}, "fallback IDs"),
        ({"fallback_region_ids": ("other",)}, "fallback IDs"),
        ({"mask_recovered": 1}, "recovered IDs"),
        ({"recovered_region_ids": ("other",)}, "recovered IDs"),
        ({"context_evaluated": True}, "local methods"),
        ({"method": "v18_selective"}, "require context"),
        ({"regions": (region(None), region(None))}, "duplicate detector"),
        ({"regions": (region(None, "unavailable"),)}, "complete detector cohort"),
    ],
)
def test_decision_contract(changes, message):
    q = generated()
    valid = cohort(q, new="target")[2]
    with pytest.raises(ValueError, match=message):
        updated(valid, **changes)


def test_oracle_has_no_attempts_and_reproduces_truth():
    q = generated()
    for estimate in [region(None, attempt=True, iou=1.0), region(None, iou=0.8)]:
        with pytest.raises(ValueError, match="oracle"):
            stage(q, "oracle", (estimate,))


def test_local_selective_trace_and_veto():
    q = generated()
    labels = [synthetic_label(q)]
    rows = cohort(q, new="target")
    bad = updated(rows[3], regions=(region(None, iou=0.4), *rows[3].regions[1:]))
    with pytest.raises(ValueError, match="same mask trace"):
        summary([q], [*rows[:3], bad, rows[4]], labels)
    bad = updated(rows[3], candidate_id="other")
    with pytest.raises(ValueError, match="promote or change"):
        summary([q], [*rows[:3], bad, rows[4]], labels)
    bad = updated(
        rows[3],
        candidate_id=None,
        status="insufficient_evidence",
        context_evaluated=False,
    )
    with pytest.raises(ValueError, match="unique local"):
        summary([q], [*rows[:3], bad, rows[4]], labels)
    rows = cohort(q)
    bad = updated(rows[3], status="ambiguous")
    with pytest.raises(ValueError, match="skipped context"):
        summary([q], [*rows[:3], bad, rows[4]], labels)


@pytest.mark.parametrize(
    ("before", "after", "message"),
    [
        (region(None), region(None, attempt=True), "preserve"),
        (region(None), region(None, mask_digest="b" * 64), "preserve"),
        (region(None, "ambiguous"), region(None, attempt=True), "preserve"),
        (region(None, "unavailable"), region(None), "without an adaptive attempt"),
        (
            region(None, "unavailable"),
            region(None, "unavailable", truth=False),
            "truth availability",
        ),
    ],
)
def test_recovery_preserves_mask_lineage(before, after, message):
    q = generated()
    labels = [synthetic_label(q)]
    rest = (region("target"), region("other"))
    rows = cohort(q, previous=(before, *rest), adaptive=(after, *rest))
    with pytest.raises(ValueError, match=message):
        summary([q], rows, labels)


def test_cohort_and_oracle_truth_must_match():
    q = generated()
    labels = [synthetic_label(q)]
    rows = cohort(q)
    missing = stage(q, "v18_local", rows[2].regions[:2])
    with pytest.raises(ValueError, match="bounded detector cohort"):
        summary([q], [*rows[:2], missing, *rows[3:]], labels)
    bad = updated(
        rows[4],
        regions=(region(None, "unavailable", truth=False), *rows[4].regions[1:]),
    )
    with pytest.raises(ValueError, match="same declared mask cohort"):
        summary([q], [*rows[:4], bad], labels)
    with pytest.raises(ValueError, match="method coverage"):
        summary([q], rows[:-1], labels)


def test_physical_cannot_claim_mask_truth_or_oracle():
    q = manifest()
    rows = cohort(q)
    bad = updated(rows[0], regions=(region(None), *rows[0].regions[1:]))
    with pytest.raises(ValueError, match="physical mask truth"):
        summary([q], [bad, *rows[1:]])
    oracle = stage(
        q,
        "oracle",
        tuple(
            region(r.candidate_id, "unavailable", truth=False) for r in rows[0].regions
        ),
    )
    with pytest.raises(ValueError, match="oracle is only valid"):
        summary([q], [*rows, oracle])


def test_early_stop_and_empty_trace_require_agreement():
    q = generated(candidates=())
    labels = [synthetic_label(q, "absent")]
    methods = ["v17_local", "v17_selective", "v18_local", "v18_selective", "oracle"]
    rows = [stage(q, method, (), status="candidate_missing") for method in methods]
    report = summary([q], rows, labels)
    assert report["adaptive_recovery"]["previously_unavailable_regions"] == 0
    assert report["methods"]["v18_selective"]["mask_quality"]["regions"] == 0
    bad = updated(rows[-1], status="reference_unavailable")
    with pytest.raises(ValueError, match="agree on an early detector stop"):
        summary([q], [*rows[:-1], bad], labels)
    normal = generated("normal")
    normal_labels = [synthetic_label(normal)]
    rows = cohort(normal)
    bad = updated(rows[0], regions=())
    with pytest.raises(ValueError, match="early stop"):
        summary([normal], [bad, *rows[1:]], normal_labels)
    early = updated(rows[0], regions=(), status="reference_unavailable")
    early_veto = updated(early, method="v17_selective")
    with pytest.raises(ValueError, match="same detector regions"):
        summary([normal], [early, early_veto, *rows[2:]], normal_labels)


def test_cli_creates_new_report_and_preserves_old(tmp_path, capsys):
    q = generated()
    rows = cohort(q)
    for name, records in (
        ("queries", [q]),
        ("decisions", rows),
        ("labels", [synthetic_label(q)]),
    ):
        (tmp_path / f"{name}.jsonl").write_text(
            "\n".join(record.model_dump_json() for record in records) + "\n",
            encoding="utf-8",
        )
    output = tmp_path / "report.json"
    args = [
        "--root",
        str(tmp_path),
        "--queries",
        str(tmp_path / "queries.jsonl"),
        "--decisions",
        str(tmp_path / "decisions.jsonl"),
        "--labels",
        str(tmp_path / "labels.jsonl"),
        "--output",
        str(output),
    ]
    assert main(args) == 0
    assert json.loads(output.read_text()) == evaluate_adaptive_mask_study(
        [q], rows, [synthetic_label(q)]
    )
    assert main(args) == 2
    assert "Cannot write" in capsys.readouterr().err
