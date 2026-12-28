"""Regression contracts for the bounded recovery and adaptive veto study."""

import json

import pytest
from test_perception_foreground_roi import manifest
from test_perception_mask_study import generated, synthetic_label, updated
from test_perception_paired_roi import OTHER, TARGET, label

from venom_module_cooperation_lab.perception.recovery_study import (
    RecoveryDecision,
    evaluate_recovery_study,
    main,
)


def decision(q, method, selected=None, **changes):
    values = {
        "version": 1,
        "query_id": q.query_id,
        "method": method,
        "candidate_id": selected,
        "status": "supported" if selected else "insufficient_evidence",
        "elapsed_ms": 4.0,
        "recovery_attempts": 0,
        "mask_recovered": 0,
        "context_evaluated": False,
    }
    return RecoveryDecision(**(values | changes))


def paired(
    q,
    baseline=None,
    recovered=None,
    adaptive=None,
    oracle=None,
    attempts=0,
    masks=0,
    **changes,
):
    stage = {"recovery_attempts": attempts, "mask_recovered": masks}
    rows = [
        decision(q, "baseline", baseline, **changes),
        decision(q, "recovered", recovered, **({"elapsed_ms": 5.0} | stage | changes)),
        decision(
            q,
            "adaptive",
            adaptive,
            **(
                {"elapsed_ms": 7.0}
                | stage
                | changes
                | {"context_evaluated": recovered is not None}
            ),
        ),
    ]
    if q.data_kind == "synthetic":
        rows.append(
            decision(
                q,
                "oracle",
                oracle,
                **(
                    {"elapsed_ms": 8.0, "context_evaluated": oracle is not None}
                    | changes
                ),
            )
        )
    return rows


def test_paired_recovery_costs_gains_and_context_veto_breakdown():
    gain = generated("gain", stratum="changed_background_same")
    lost = generated("lost", stratum="changed_background_same")
    false = generated("false", stratum="shared_background_different")
    uncertain = generated("uncertain", stratum="shared_background_different")
    queries = [gain, lost, false, uncertain]
    rows = (
        paired(
            gain,
            recovered="target",
            adaptive="target",
            oracle="target",
            attempts=2,
            masks=1,
        )
        + paired(lost, baseline="target", recovered="target", oracle="target")
        + paired(false, baseline="other", recovered="other", attempts=1, masks=1)
        + paired(uncertain, attempts=1)
    )
    labels = [
        synthetic_label(gain),
        synthetic_label(lost),
        synthetic_label(false, "absent"),
        synthetic_label(uncertain, "ambiguous"),
    ]
    report = evaluate_recovery_study(queries, rows, labels)
    assert report["methods"] == ["baseline", "recovered", "adaptive", "oracle"]
    summary = report["splits"]["test"]
    methods = summary["methods"]
    recovered = methods["recovered"]
    assert recovered["recovery_attempts"] == 4
    assert recovered["masks_recovered"] == 2
    assert recovered["mask_recovery_rate"] == 0.5
    assert recovered["recovery_queries"] == 3
    assert recovered["context_evaluations"] == 0
    assert recovered["synthetic"]["gained_over_baseline"] == 1
    assert recovered["synthetic"]["lost_to_baseline"] == 0
    assert recovered["synthetic"]["false_selections"] == 1
    adaptive = methods["adaptive"]
    assert adaptive["recovery_attempts"] == 4
    assert adaptive["context_evaluations"] == 3
    assert adaptive["elapsed_ms"] == {"count": 4, "p50": 7, "p95": 7, "max": 7}
    assert adaptive["paired_delta_elapsed_ms_to_baseline"]["p95"] == 3
    assert adaptive["synthetic"]["gained_over_baseline"] == 1
    assert adaptive["synthetic"]["lost_to_baseline"] == 1
    assert adaptive["synthetic"]["false_selections"] == 0
    assert adaptive["synthetic"]["abstain"] == 3
    assert methods["oracle"]["context_evaluations"] == 2
    assert methods["oracle"]["mask_recovery_rate"] is None
    veto = summary["context_veto_comparison"]
    assert veto["recovered_selections"] == 3
    assert veto["retained_selections"] == 1
    assert veto["vetoed_selections"] == 2
    assert veto["veto_rate_recovered_selections"] == pytest.approx(2 / 3)
    assert veto["paired_delta_elapsed_ms_to_recovered"]["p50"] == 2.0
    assert veto["synthetic"] == {
        "labelled_queries": 4,
        "correct_selections_vetoed": 1,
        "false_selections_vetoed": 1,
    }
    negatives = summary["control_strata"]["shared_background_different"]
    assert (
        negatives["context_veto_comparison"]["synthetic"]["false_selections_vetoed"]
        == 1
    )
    assert (
        negatives["methods"]["adaptive"]["synthetic"]["recovery_rate_present"] is None
    )


def test_unlabelled_physical_stage_counts_and_independent_labels():
    daylight = manifest("daylight", stratum="daylight_offline")
    dusk = manifest("dusk", stratum="dusk_offline", annotation_provenance="automatic")
    rows = paired(daylight, recovered="target", adaptive="target", attempts=1, masks=1)
    rows += paired(dusk, recovered="other", attempts=1)
    labels = [label(dusk, provenance="automatic")]
    report = evaluate_recovery_study([daylight, dusk], rows, labels)
    assert not report["physical_identity_truth_available"]
    assert report["methods"] == ["baseline", "recovered", "adaptive"]
    summary = report["splits"]["test"]
    assert summary["methods"]["adaptive"]["physical"] is None
    assert summary["methods"]["adaptive"]["synthetic"] is None
    assert summary["context_veto_comparison"]["physical"] is None
    assert summary["methods"]["adaptive"]["recovery_attempts"] == 2
    assert (
        summary["control_strata"]["dusk_offline"]["methods"]["adaptive"]["abstentions"]
        == 1
    )
    independent = evaluate_recovery_study(
        [daylight, dusk], rows, [label(daylight), *labels]
    )
    assert independent["physical_identity_truth_available"]
    scored = independent["splits"]["test"]["methods"]["adaptive"]["physical"]
    assert scored["labelled_queries"] == scored["correct"] == 1


@pytest.mark.parametrize(
    ("method", "changes", "error"),
    [
        ("recovered", {"recovery_attempts": 6}, "less than or equal"),
        ("recovered", {"recovery_attempts": -1}, "greater than or equal"),
        ("recovered", {"recovery_attempts": True}, "valid integer"),
        ("recovered", {"mask_recovered": 1}, "exceed recovery attempts"),
        ("recovered", {"context_evaluated": 1}, "valid boolean"),
        ("baseline", {"recovery_attempts": 1}, "requires a recovered"),
        ("oracle", {"recovery_attempts": 1}, "requires a recovered"),
        ("baseline", {"context_evaluated": True}, "requires an adaptive"),
        ("recovered", {"context_evaluated": True}, "requires an adaptive"),
        (
            "adaptive",
            {"candidate_id": "target", "status": "supported"},
            "require context",
        ),
        (
            "oracle",
            {"candidate_id": "target", "status": "supported"},
            "require context",
        ),
    ],
)
def test_stage_constraints(method, changes, error):
    q = generated()
    with pytest.raises(ValueError, match=error):
        decision(q, method, **changes)


@pytest.mark.parametrize(
    ("method", "changes", "error"),
    [
        ("adaptive", {"mask_recovered": 0}, "reproduce the recovered mask counts"),
        (
            "adaptive",
            {"candidate_id": None, "status": "ambiguous", "context_evaluated": False},
            "only on a recovered proposal",
        ),
        ("adaptive", {"candidate_id": "other"}, "cannot promote or change"),
        (
            "recovered",
            {"candidate_id": None, "status": "insufficient_evidence"},
            "only on a recovered proposal",
        ),
    ],
)
def test_paired_stages_must_reuse_masks_and_the_recovered_proposal(
    method, changes, error
):
    q = generated()
    rows = paired(q, recovered="target", adaptive="target", attempts=2, masks=1)
    changed = [updated(row, **changes) if row.method == method else row for row in rows]
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match=error):
        evaluate_recovery_study([q], changed, labels)


def test_stage_work_bound_and_oracle_provenance():
    q = generated()
    rows = paired(q, attempts=4)
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match="exceed detector region count"):
        evaluate_recovery_study([q], rows, labels)
    unavailable = updated(q, candidates=(TARGET, updated(OTHER, detector_roi=None)))
    rows = paired(unavailable, attempts=1)
    labels = [synthetic_label(unavailable)]
    with pytest.raises(ValueError, match="outside the bounded detector cohort"):
        evaluate_recovery_study([unavailable], rows, labels)
    abstentions = paired(unavailable)
    report = evaluate_recovery_study([unavailable], abstentions, labels)
    assert report["splits"]["test"]["methods"]["adaptive"]["abstentions"] == 1
    physical = manifest()
    wrong_oracle = decision(physical, "oracle")
    physical_rows = paired(physical) + [wrong_oracle]
    with pytest.raises(ValueError, match="only valid for generated"):
        evaluate_recovery_study([physical], physical_rows)


def test_complete_cohort_and_split_boundary():
    q = generated()
    rows = paired(q)
    labels = [synthetic_label(q)]
    for invalid_rows in (rows[:-1], [*rows, rows[0]], []):
        with pytest.raises(ValueError):
            evaluate_recovery_study([q], invalid_rows, labels)
    with pytest.raises(ValueError, match="independently generated truth"):
        evaluate_recovery_study([q], rows)
    dev = generated("dev", split="dev", session_id=q.session_id)
    combined_rows = rows + paired(dev)
    combined_labels = [*labels, synthetic_label(dev)]
    with pytest.raises(ValueError, match="shared between splits"):
        evaluate_recovery_study([q, dev], combined_rows, combined_labels)


def test_cli_round_trip_and_rejects_duplicate_output(tmp_path, capsys):
    physical = manifest()
    records = {"queries": [physical], "decisions": paired(physical)}
    args = ["--root", str(tmp_path)]
    for name, models in records.items():
        path = tmp_path / name
        path.write_text("\n".join(model.model_dump_json() for model in models))
        args.extend([f"--{name}", str(path)])
    assert main(args) == 0
    expected = json.loads(capsys.readouterr().out)
    output = tmp_path / "report.json"
    assert main([*args, "--output", str(output)]) == 0
    assert json.loads(output.read_text()) == expected
    assert main([*args, "--output", str(output)]) == 2
    assert "Cannot write recovery study report" in capsys.readouterr().err
