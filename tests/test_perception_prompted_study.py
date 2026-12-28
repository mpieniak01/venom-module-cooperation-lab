"""Frozen V14 policy, paired evidence and independent-label regressions."""

import json

import pytest
from test_perception_foreground_roi import manifest
from test_perception_mask_study import generated, synthetic_label, updated
from test_perception_paired_roi import OTHER, TARGET, label

from venom_module_cooperation_lab.perception.prompted_study import (
    PromptedDecision,
    PromptedRegion,
    bounded_cohort,
    evaluate_prompted_study,
    main,
    select_prompted,
    should_escalate,
)


def region(cid, source, synthetic):
    available = source != "unavailable"
    measured = synthetic and available
    oracle = source == "generator_oracle"
    return PromptedRegion(
        candidate_id=cid,
        mask_source=source,
        iou=(1.0 if oracle else 0.6) if measured else None,
        retained_true=(4 if oracle else 3) if measured else None,
        retained_false=(0 if oracle else 1) if measured else None,
        truth_supported=4 if measured else None,
    )


def stage(q, method, status, candidate=None, *, source=None):
    invoked = method == "prompted" and bounded_cohort(q)
    if source is None:
        source = (
            "unavailable"
            if not bounded_cohort(q)
            else "generator_oracle"
            if method == "oracle"
            else "instance_prompted"
            if invoked
            else "instance_cheap"
        )
    return PromptedDecision(
        version=1,
        query_id=q.query_id,
        method=method,
        candidate_id=candidate,
        status=status,
        elapsed_ms=8.0 if invoked else 2.0,
        prompted_invoked=invoked,
        regions=tuple(
            region(cid, source, q.data_kind == "synthetic")
            for cid in (None, *(item.candidate_id for item in q.candidates))
        ),
    )


def cohort(
    q,
    *,
    base_status="reference_unavailable",
    base_candidate=None,
    model_status="supported",
    model_candidate="target",
):
    base = stage(q, "baseline", base_status, base_candidate)
    model = stage(q, "prompted", model_status, model_candidate)
    rows = [base, model, select_prompted(base, model)]
    if q.data_kind == "synthetic":
        rows.append(stage(q, "oracle", "supported", "target"))
    return rows


@pytest.mark.parametrize(
    ("status", "count", "bounded", "expected"),
    [
        ("supported", 1, True, True),
        ("supported", 4, True, True),
        ("supported", 4, False, False),
        ("candidate_unavailable", 2, True, True),
        ("reference_unavailable", 1, True, True),
        ("reference_unavailable", 3, True, False),
        ("candidate_unavailable", 3, True, False),
        ("candidate_missing", 2, True, False),
        ("insufficient_evidence", 2, True, False),
        ("ambiguous", 2, True, False),
        ("supported", 0, True, False),
        ("supported", 5, True, False),
    ],
)
def test_frozen_policy_scope(status, count, bounded, expected):
    assert should_escalate(status, count, bounded=bounded) is expected


@pytest.mark.parametrize(
    (
        "base_status",
        "base_id",
        "model_status",
        "model_id",
        "result_status",
        "result_id",
    ),
    [
        ("supported", "target", "supported", "target", "supported", "target"),
        ("supported", "target", "supported", "other", "ambiguous", None),
        (
            "supported",
            "target",
            "reference_unavailable",
            None,
            "insufficient_evidence",
            None,
        ),
        ("supported", "target", "ambiguous", None, "insufficient_evidence", None),
        ("reference_unavailable", None, "supported", "target", "supported", "target"),
        ("candidate_unavailable", None, "ambiguous", None, "ambiguous", None),
        (
            "insufficient_evidence",
            None,
            "supported",
            "target",
            "insufficient_evidence",
            None,
        ),
        ("ambiguous", None, "supported", "target", "ambiguous", None),
    ],
)
def test_selective_confirmation_and_abstention(
    base_status, base_id, model_status, model_id, result_status, result_id
):
    q = generated()
    base, model, selected, oracle = cohort(
        q,
        base_status=base_status,
        base_candidate=base_id,
        model_status=model_status,
        model_candidate=model_id,
    )
    invoked = base_status in {
        "supported",
        "reference_unavailable",
        "candidate_unavailable",
    }
    assert (selected.status, selected.candidate_id) == (result_status, result_id)
    assert selected.prompted_invoked is invoked
    assert selected.regions == (model.regions if invoked else base.regions)
    assert selected.elapsed_ms == (10.0 if invoked else 2.0)
    evaluate_prompted_study([q], [base, model, selected, oracle], [synthetic_label(q)])


def test_paired_metric_denominators_and_invocation_reduction():
    p = generated("p", stratum="same")
    n = generated("n", stratum="different")
    positive = cohort(p)
    negative = cohort(
        n, base_status="ambiguous", model_status="supported", model_candidate="other"
    )
    base = positive[0]
    positive[0] = updated(
        base, regions=(region(None, "unavailable", True), *base.regions[1:])
    )
    report = evaluate_prompted_study(
        [p, n], positive + negative, [synthetic_label(p), synthetic_label(n, "absent")]
    )
    methods = report["splits"]["test"]["methods"]
    assert methods["baseline"]["quality"]["mean_iou_all_detector_regions"] == 0.5
    assert (
        methods["baseline"]["quality"]["feature_recall_known_truth_regions"] == 15 / 24
    )
    assert methods["prompted"]["synthetic"]["false_selections"] == 1
    assert methods["selective"]["synthetic"]["correct"] == 1
    assert methods["selective"]["synthetic"]["false_selections"] == 0
    assert methods["selective"]["prompted_invocation_rate"] == 0.5
    assert methods["selective"]["paired_delta_elapsed_ms_to_prompted"]["p50"] == -2
    assert report["prompted_invocation_comparison"]["test"] == {
        "comparison_invocations": 2,
        "selective_invocations": 1,
        "invocations_saved": 1,
        "relative_invocation_reduction": 0.5,
    }
    assert report["splits"]["test"]["control_strata"]["different"]["queries"] == 1


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"candidates": ()}, "candidate_missing"),
        ({"reference_detector_roi": None}, "reference_unavailable"),
        (
            {"candidates": (TARGET, updated(OTHER, detector_roi=None))},
            "candidate_unavailable",
        ),
        (
            {
                "candidates": tuple(
                    updated(TARGET, candidate_id=str(index)) for index in range(5)
                )
            },
            "candidate_unavailable",
        ),
    ],
)
def test_unbounded_cohorts_have_no_mask_work(changes, status):
    q = generated(**changes)
    rows = [stage(q, method, status) for method in ("baseline", "prompted", "oracle")]
    rows.insert(2, select_prompted(rows[0], rows[1]))
    labels = [synthetic_label(q, "absent")]
    report = evaluate_prompted_study([q], rows, labels)
    assert not bounded_cohort(q)
    assert (
        report["prompted_invocation_comparison"]["test"][
            "relative_invocation_reduction"
        ]
        is None
    )
    assert (
        report["splits"]["test"]["methods"]["selective"]["quality"]["available_regions"]
        == 0
    )
    invoked = updated(rows[1], prompted_invoked=True)
    with pytest.raises(ValueError, match="work limit"):
        evaluate_prompted_study([q], [rows[0], invoked, *rows[2:]], labels)
    altered_cost = updated(rows[1], elapsed_ms=0.0)
    with pytest.raises(ValueError, match="chosen stage"):
        evaluate_prompted_study([q], [rows[0], altered_cost, *rows[2:]], labels)


def test_physical_automatic_labels_do_not_score_and_oracle_not_admitted():
    a = manifest("automatic", annotation_provenance="automatic")
    b = manifest("manual", session_id="manual")
    rows = cohort(a) + cohort(b)
    report = evaluate_prompted_study(
        [a, b], rows, [label(a, provenance="automatic"), label(b)]
    )
    assert report["physical_identity_truth_available"]
    assert report["methods"] == ["baseline", "prompted", "selective"]
    results = report["splits"]["test"]["methods"]["selective"]
    assert results["physical"]["labelled_queries"] == 1
    assert results["physical"]["correct"] == 1
    assert results["quality"]["mean_iou_available"] is None
    assert not report["qualification"]["passed"]
    assert (
        evaluate_prompted_study([a], rows[:3], [label(a, provenance="automatic")])[
            "splits"
        ]["test"]["methods"]["selective"]["physical"]
        is None
    )
    oracle = stage(a, "oracle", "supported", "target", source="instance_cheap")
    with pytest.raises(ValueError, match="only valid"):
        evaluate_prompted_study([a], [*rows[:3], oracle])
    physical = updated(
        rows[0], regions=(region(None, "instance_cheap", True), *rows[0].regions[1:])
    )
    with pytest.raises(ValueError, match="physical mask truth"):
        evaluate_prompted_study([a], [physical, *rows[1:3]])


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: rows[:-1],
        lambda rows: rows + [rows[0]],
        lambda rows: [updated(rows[0], query_id="foreign"), *rows[1:]],
        lambda rows: [updated(rows[0], regions=rows[0].regions[:-1]), *rows[1:]],
        lambda rows: [
            updated(rows[0], regions=(*rows[0].regions, rows[0].regions[0])),
            *rows[1:],
        ],
        lambda rows: [rows[0], updated(rows[1], prompted_invoked=False), *rows[2:]],
        lambda rows: [*rows[:2], updated(rows[2], prompted_invoked=False), rows[3]],
        lambda rows: [*rows[:2], updated(rows[2], elapsed_ms=2.0), rows[3]],
        lambda rows: [*rows[:2], updated(rows[2], candidate_id="other"), rows[3]],
        lambda rows: [
            updated(
                rows[0],
                regions=(region(None, "generator_oracle", True), *rows[0].regions[1:]),
            ),
            *rows[1:],
        ],
        lambda rows: [
            updated(
                rows[0],
                regions=(
                    updated(rows[0].regions[0], truth_supported=5),
                    *rows[0].regions[1:],
                ),
            ),
            *rows[1:],
        ],
    ],
)
def test_rejects_misaligned_methods_sources_policy_and_denominators(change):
    q = generated()
    decisions = change(cohort(q))
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError):
        evaluate_prompted_study([q], decisions, labels)


def test_strict_decision_and_selective_inputs():
    q = generated()
    base, model, _, oracle = cohort(q)
    with pytest.raises(ValueError, match="only run"):
        updated(oracle, prompted_invoked=True)
    unavailable = (region(None, "unavailable", True), *model.regions[1:])
    with pytest.raises(ValueError, match="all competing"):
        updated(model, regions=unavailable)
    with pytest.raises(ValueError, match="paired baseline"):
        select_prompted(model, base)
    different = updated(model, query_id="different")
    with pytest.raises(ValueError, match="paired baseline"):
        select_prompted(base, different)


def test_selective_cannot_skip_required_confirmation():
    q = generated()
    base, model, _, oracle = cohort(q, base_status="supported", base_candidate="target")
    skipped = base.model_copy(update={"method": "selective"})
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match="frozen policy"):
        evaluate_prompted_study([q], [base, model, skipped, oracle], labels)


def test_cli_and_invalid_truth(tmp_path, capsys):
    q = generated()
    rows = cohort(q)
    args = ["--root", str(tmp_path)]
    for name, records in (
        ("queries", [q]),
        ("decisions", rows),
        ("labels", [synthetic_label(q)]),
    ):
        path = tmp_path / name
        path.write_text(
            "\n".join(record.model_dump_json() for record in records),
            encoding="utf-8",
        )
        args.extend([f"--{name}", str(path)])
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["version"] == 1
    (tmp_path / "labels").write_text("{}", encoding="utf-8")
    assert main(args) == 2
    assert "Invalid prompted study inputs." in capsys.readouterr().err
    with pytest.raises(ValueError, match="independently generated"):
        evaluate_prompted_study([q], rows, None)
