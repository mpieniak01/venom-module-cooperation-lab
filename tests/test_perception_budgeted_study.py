"""Independent checks of the V17 stage and paired evaluation contract."""

import json

import pytest
from test_perception_foreground_roi import manifest
from test_perception_mask_study import generated, synthetic_label, updated
from test_perception_paired_roi import OTHER, TARGET, label

from venom_module_cooperation_lab.perception.budgeted_study import (
    BudgetedDecision,
    evaluate_budgeted_study,
    main,
)


def decision(q, method, selected=None, **changes):
    return BudgetedDecision(
        **(
            {
                "version": 1,
                "query_id": q.query_id,
                "method": method,
                "candidate_id": selected,
                "status": "supported" if selected else "insufficient_evidence",
                "elapsed_ms": 4.0,
                "fallback_attempts": 0,
                "mask_recovered": 0,
                "context_evaluated": False,
            }
            | changes
        )
    )


def paired(
    q,
    baseline=None,
    full=None,
    local=None,
    candidate=None,
    oracle=None,
    attempts=0,
    masks=0,
):
    region_ids = (None, *(item.candidate_id for item in q.candidates), "outside")
    stage = {
        "fallback_attempts": attempts,
        "fallback_region_ids": region_ids[:attempts],
        "mask_recovered": masks,
    }
    rows = [
        decision(q, "baseline", baseline),
        decision(
            q, "full_veto", full, context_evaluated=baseline is not None, elapsed_ms=6.0
        ),
        decision(q, "candidate_local", local, elapsed_ms=5.0, **stage),
        decision(
            q,
            "candidate",
            candidate,
            context_evaluated=local is not None,
            elapsed_ms=7.0,
            **stage,
        ),
    ]
    if q.data_kind == "synthetic":
        rows.append(decision(q, "oracle", oracle, context_evaluated=oracle is not None))
    return rows


def test_paired_results_and_veto_counts():
    gain = generated("gain")
    lost = generated("lost")
    neg = generated("negative", stratum="shared_background_different")
    labels = [
        synthetic_label(gain),
        synthetic_label(lost),
        synthetic_label(neg, "absent"),
    ]
    decisions = (
        paired(
            gain,
            local="target",
            candidate="target",
            oracle="target",
            attempts=2,
            masks=1,
        )
        + paired(
            lost, baseline="target", full="target", local="target", oracle="target"
        )
        + paired(neg, baseline="other", local="other", attempts=1)
    )
    report = evaluate_budgeted_study([gain, lost, neg], decisions, labels)
    assert report["methods"] == [
        "baseline",
        "full_veto",
        "candidate_local",
        "candidate",
        "oracle",
    ]
    summary = report["splits"]["test"]
    candidate = summary["methods"]["candidate"]
    assert candidate["fallback_attempts"] == 3
    assert candidate["fallback_masks_accepted"] == 1
    assert candidate["fallback_queries"] == 2
    assert candidate["fallback_acceptance_rate"] == pytest.approx(1 / 3)
    assert candidate["context_evaluations"] == 3
    assert candidate["synthetic"]["gained_over_baseline"] == 1
    assert candidate["synthetic"]["lost_to_baseline"] == 1
    assert candidate["synthetic"]["false_selections"] == 0
    assert candidate["paired_delta_elapsed_ms_to_baseline"]["p95"] == 3
    assert summary["full_veto_comparison"]["synthetic"]["false_selections_vetoed"] == 1
    assert summary["candidate_veto_comparison"]["synthetic"] == {
        "labelled_queries": 3,
        "correct_selections_vetoed": 1,
        "false_selections_vetoed": 1,
    }


def test_unlabelled_physical_and_independent_truth():
    q = manifest()
    automatic = manifest("automatic", annotation_provenance="automatic")
    rows = paired(q, local="target", candidate="target", attempts=1, masks=1) + paired(
        automatic
    )
    result = evaluate_budgeted_study(
        [q, automatic], rows, [label(automatic, provenance="automatic")]
    )
    assert not result["physical_identity_truth_available"]
    assert result["splits"]["test"]["methods"]["candidate"]["physical"] is None
    result = evaluate_budgeted_study(
        [q, automatic], rows, [label(q), label(automatic, provenance="automatic")]
    )
    assert result["physical_identity_truth_available"]
    assert result["splits"]["test"]["methods"]["candidate"]["physical"]["correct"] == 1


@pytest.mark.parametrize(
    ("method", "changes", "error"),
    [
        ("candidate_local", {"fallback_attempts": 6}, "less than or equal"),
        ("candidate_local", {"fallback_attempts": -1}, "greater than or equal"),
        ("candidate_local", {"fallback_attempts": True}, "valid integer"),
        ("candidate_local", {"mask_recovered": 1}, "exceed attempts"),
        ("baseline", {"fallback_attempts": 1}, "requires a budgeted method"),
        ("oracle", {"fallback_attempts": 1}, "requires a budgeted method"),
        ("candidate_local", {"fallback_attempts": 1}, "match attempt count"),
        (
            "candidate_local",
            {"fallback_attempts": 2, "fallback_region_ids": (None, None)},
            "one attempt per region",
        ),
        ("candidate_local", {"context_evaluated": True}, "cannot evaluate context"),
        ("baseline", {"context_evaluated": True}, "cannot evaluate context"),
        (
            "full_veto",
            {"candidate_id": "target", "status": "supported"},
            "require context evaluation",
        ),
        (
            "candidate",
            {"candidate_id": "target", "status": "supported"},
            "require context evaluation",
        ),
        (
            "oracle",
            {"candidate_id": "target", "status": "supported"},
            "require context evaluation",
        ),
    ],
)
def test_record_validation(method, changes, error):
    q = generated()
    with pytest.raises(ValueError, match=error):
        decision(q, method, **changes)


@pytest.mark.parametrize(
    ("method", "changes", "error"),
    [
        ("candidate", {"mask_recovered": 0}, "reproduce the local mask counts"),
        (
            "candidate",
            {"fallback_region_ids": (None, "other")},
            "reproduce the local fallback regions",
        ),
        (
            "full_veto",
            {
                "candidate_id": None,
                "status": "insufficient_evidence",
                "context_evaluated": False,
            },
            "full veto requires context",
        ),
        (
            "candidate",
            {"candidate_id": None, "status": "ambiguous", "context_evaluated": False},
            "only on a local proposal",
        ),
        ("candidate", {"candidate_id": "other"}, "cannot promote or change"),
        ("full_veto", {"candidate_id": "other"}, "cannot promote or change"),
        (
            "candidate_local",
            {"candidate_id": None, "status": "insufficient_evidence"},
            "only on a local proposal",
        ),
    ],
)
def test_paired_stage_constraints(method, changes, error):
    q = generated()
    rows = paired(
        q,
        baseline="target",
        full="target",
        local="target",
        candidate="target",
        attempts=2,
        masks=1,
    )
    rows = [updated(row, **changes) if row.method == method else row for row in rows]
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match=error):
        evaluate_budgeted_study([q], rows, labels)


def test_bounds_and_oracle_provenance():
    q = generated()
    rows = paired(q, attempts=4)
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match="exceed detector region count"):
        evaluate_budgeted_study([q], rows, labels)
    rows = paired(q, attempts=1)
    rows[2] = updated(rows[2], fallback_region_ids=("outside",))
    with pytest.raises(ValueError, match="outside query cohort"):
        evaluate_budgeted_study([q], rows, labels)
    unavailable = updated(q, candidates=(TARGET, updated(OTHER, detector_roi=None)))
    unavailable_rows = paired(unavailable, attempts=1)
    unavailable_labels = [synthetic_label(unavailable)]
    with pytest.raises(ValueError, match="outside the bounded detector cohort"):
        evaluate_budgeted_study([unavailable], unavailable_rows, unavailable_labels)
    # The full-context comparator can inspect multiple candidates before abstaining.
    rows = paired(q)
    rows[1] = updated(rows[1], context_evaluated=True)
    assert (
        evaluate_budgeted_study([q], rows, [synthetic_label(q)])["splits"]["test"][
            "methods"
        ]["full_veto"]["context_evaluations"]
        == 1
    )
    physical = manifest()
    physical_rows = paired(physical) + [decision(physical, "oracle")]
    with pytest.raises(ValueError, match="only valid for generated"):
        evaluate_budgeted_study([physical], physical_rows)


def test_complete_cohort_and_split_boundary():
    q = generated()
    rows = paired(q)
    labels = [synthetic_label(q)]
    for invalid_rows in (rows[:-1], [*rows, rows[0]], []):
        with pytest.raises(ValueError):
            evaluate_budgeted_study([q], invalid_rows, labels)
    with pytest.raises(ValueError, match="independently generated truth"):
        evaluate_budgeted_study([q], rows)
    dev = generated("dev", split="dev", session_id=q.session_id)
    mixed_rows = rows + paired(dev)
    mixed_labels = [*labels, synthetic_label(dev)]
    with pytest.raises(ValueError, match="shared between splits"):
        evaluate_budgeted_study([q, dev], mixed_rows, mixed_labels)


def test_cli_round_trip_and_rejects_duplicate_output(tmp_path, capsys):
    q = manifest()
    args = ["--root", str(tmp_path)]
    for name, models in {"queries": [q], "decisions": paired(q)}.items():
        path = tmp_path / name
        path.write_text("\n".join(model.model_dump_json() for model in models))
        args.extend([f"--{name}", str(path)])
    assert main(args) == 0
    expected = json.loads(capsys.readouterr().out)
    output = tmp_path / "report.json"
    assert main([*args, "--output", str(output)]) == 0
    assert json.loads(output.read_text()) == expected
    assert main([*args, "--output", str(output)]) == 2
    assert "Cannot write budgeted study report" in capsys.readouterr().err
