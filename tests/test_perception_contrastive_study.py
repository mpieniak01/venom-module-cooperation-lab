"""Paired contrastive evaluation must preserve the evidence and truth boundaries."""

import json

import pytest
from test_perception_foreground_roi import manifest
from test_perception_mask_study import generated, synthetic_label, updated
from test_perception_paired_roi import OTHER, TARGET, label

from venom_module_cooperation_lab.perception.contrastive_study import (
    ContrastiveDecision,
    evaluate_contrastive_study,
    main,
)


def decision(q, method, selected=None, **changes):
    values = {
        "version": 1,
        "query_id": q.query_id,
        "method": method,
        "candidate_id": selected,
        "status": "supported" if selected else "insufficient_evidence",
        "elapsed_ms": 3.0,
    }
    return ContrastiveDecision(**(values | changes))


def cohort(q, baseline=None, local=None, contrastive=None, oracle=None, **changes):
    rows = [
        decision(q, "baseline", baseline, **changes),
        decision(q, "local", local, **({"elapsed_ms": 5.0} | changes)),
        decision(q, "contrastive", contrastive, **({"elapsed_ms": 6.0} | changes)),
    ]
    if q.data_kind == "synthetic":
        rows.append(decision(q, "oracle", oracle, **changes))
    return rows


def test_paired_outcomes_context_veto_and_strata():
    p = generated("p", stratum="changed_background_same")
    n = generated("n", stratum="shared_background_different")
    a = generated("a", stratum="shared_background_different")
    lost = generated("l", stratum="changed_background_same")
    queries = [p, n, a, lost]
    decisions = (
        cohort(p, local="target", contrastive="target", oracle="target")
        + cohort(n, baseline="other", local="other")
        + cohort(a, local="target", contrastive="target")
        + cohort(lost, baseline="target", local="target", oracle="target")
    )
    labels = [
        synthetic_label(p),
        synthetic_label(n, "absent"),
        synthetic_label(a, "ambiguous"),
        synthetic_label(lost),
    ]
    result = evaluate_contrastive_study(queries, decisions, labels)
    summary = result["splits"]["test"]
    assert result["methods"] == ["baseline", "local", "contrastive", "oracle"]
    contrastive = summary["methods"]["contrastive"]
    assert contrastive["queries"] == 4
    assert contrastive["selections"] == 2
    assert contrastive["abstentions"] == 2
    assert contrastive["status_counts"]["supported"] == 2
    assert contrastive["status_counts"]["candidate_missing"] == 0
    assert contrastive["elapsed_ms"] == {"count": 4, "p50": 6, "p95": 6, "max": 6}
    assert contrastive["paired_delta_elapsed_ms_to_baseline"]["p95"] == 3
    assert contrastive["synthetic"] == {
        "labelled_queries": 4,
        "present_queries": 2,
        "correct": 1,
        "false_selections": 1,
        "wrong": 0,
        "unjustified": 1,
        "abstain": 2,
        "recovery_rate_present": 0.5,
        "gained_over_baseline": 1,
        "lost_to_baseline": 1,
        "net_gain_rate_present": 0.0,
    }
    veto = summary["context_veto_comparison"]
    assert veto["local_selections"] == 4
    assert veto["vetoed_selections"] == 2
    assert veto["retained_selections"] == 2
    assert veto["changed_status"] == 2
    assert veto["veto_rate_local_selections"] == 0.5
    assert veto["paired_delta_elapsed_ms_to_local"]["p50"] == 1
    assert veto["synthetic"] == {
        "labelled_queries": 4,
        "correct_selections_vetoed": 1,
        "false_selections_vetoed": 1,
    }
    negative = summary["control_strata"]["shared_background_different"]
    assert negative["methods"]["contrastive"]["synthetic"]["present_queries"] == 0
    assert (
        negative["methods"]["contrastive"]["synthetic"]["recovery_rate_present"] is None
    )
    assert (
        negative["context_veto_comparison"]["synthetic"]["false_selections_vetoed"] == 1
    )


def test_physical_observability_excludes_unlabelled_and_automatic_truth():
    physical = manifest("physical", stratum="daylight_offline")
    auto = manifest("auto", annotation_provenance="automatic", stratum="dusk_offline")
    synthetic = generated("synthetic")
    decisions = (
        cohort(physical, local="target", contrastive="target")
        + cohort(auto, local="other")
        + cohort(synthetic, local="target", contrastive="target", oracle="target")
    )
    labels = [label(auto, provenance="automatic"), synthetic_label(synthetic)]
    report = evaluate_contrastive_study([physical, auto, synthetic], decisions, labels)
    assert not report["physical_identity_truth_available"]
    summary = report["splits"]["test"]
    assert summary["methods"]["oracle"]["queries"] == 1
    assert summary["methods"]["contrastive"]["physical"] is None
    assert summary["context_veto_comparison"]["physical"] is None
    dusk = summary["control_strata"]["dusk_offline"]
    assert dusk["methods"]["local"]["selections"] == 1
    assert dusk["methods"]["contrastive"]["abstentions"] == 1
    assert dusk["context_veto_comparison"]["vetoed_selections"] == 1
    assert dusk["methods"]["local"]["synthetic"] is None

    labelled = evaluate_contrastive_study(
        [physical, auto], decisions[:6], [label(physical), *labels[:1]]
    )
    assert labelled["physical_identity_truth_available"]
    assert "oracle" not in labelled["methods"]
    scored = labelled["splits"]["test"]["methods"]["contrastive"]["physical"]
    assert scored["labelled_queries"] == scored["correct"] == 1


@pytest.mark.parametrize(
    ("updates", "error"),
    [
        ({"candidate_id": None}, "differs from decision"),
        ({"status": "unknown"}, "Input should be"),
        ({"method": "selective"}, "Input should be"),
        ({"elapsed_ms": float("inf")}, "finite"),
        ({"elapsed_ms": float("nan")}, "finite"),
        ({"elapsed_ms": -1}, "greater than or equal"),
        ({"extra": True}, "Extra inputs"),
    ],
)
def test_decision_schema_rejects_invalid_values(updates, error):
    q = generated()
    record = decision(q, "local", "target")
    with pytest.raises(ValueError, match=error):
        updated(record, **updates)


@pytest.mark.parametrize(
    ("mutate", "error"),
    [
        (lambda rows: rows[:-1], "method coverage"),
        (lambda rows: [*rows, rows[0]], "duplicate method"),
        (
            lambda rows: [updated(rows[0], query_id="outside"), *rows[1:]],
            "outside manifest",
        ),
        (
            lambda rows: [*rows[:2], updated(rows[2], candidate_id="outside"), rows[3]],
            "outside available",
        ),
        (
            lambda rows: [*rows[:2], updated(rows[2], candidate_id="other"), rows[3]],
            "cannot promote or change",
        ),
        (
            lambda rows: [
                rows[0],
                updated(rows[1], candidate_id=None, status="insufficient_evidence"),
                *rows[2:],
            ],
            "cannot promote or change",
        ),
    ],
)
def test_pairs_reject_incomplete_or_inconsistent_methods(mutate, error):
    q = generated()
    good = cohort(q, local="target", contrastive="target")
    rows = mutate(good)
    labels = [synthetic_label(q)]
    with pytest.raises(ValueError, match=error):
        evaluate_contrastive_study([q], rows, labels)


def test_control_status_and_full_cohort_bounds():
    q = generated()
    other_regions = tuple(updated(OTHER, candidate_id=f"r{i}") for i in range(4))
    incomplete = updated(q, candidates=(TARGET, *other_regions))
    rows = cohort(incomplete, local="target")
    labels = [synthetic_label(incomplete)]
    with pytest.raises(ValueError, match="bounded detector cohort"):
        evaluate_contrastive_study([incomplete], rows, labels)
    manual_only = updated(OTHER, detector_roi=None)
    incomplete = updated(q, candidates=(TARGET, manual_only))
    rows = cohort(incomplete, baseline="target")
    labels = [synthetic_label(incomplete)]
    with pytest.raises(ValueError, match="bounded detector cohort"):
        evaluate_contrastive_study([incomplete], rows, labels)
    # Explicit abstentions keep the full cohort in the result.
    empty = updated(q, candidates=())
    report = evaluate_contrastive_study(
        [empty],
        cohort(empty, status="candidate_missing"),
        [synthetic_label(empty, "absent")],
    )
    assert (
        report["splits"]["test"]["methods"]["local"]["status_counts"][
            "candidate_missing"
        ]
        == 1
    )
    invalid_rows = cohort(empty)
    labels = [synthetic_label(empty, "absent")]
    with pytest.raises(ValueError, match="missing status"):
        evaluate_contrastive_study([empty], invalid_rows, labels)


def test_frozen_query_and_label_provenance():
    q = generated()
    truth = synthetic_label(q)
    rows = cohort(q)
    for queries, labels in (
        ([], []),
        ([q, q], [truth]),
        ([q], [truth, truth]),
        ([q], [updated(truth, query_id="outside")]),
        ([q], None),
        ([q], [label(q)]),
    ):
        with pytest.raises(ValueError):
            evaluate_contrastive_study(queries, rows, labels)
    physical = manifest()
    physical_rows = cohort(physical)
    with pytest.raises(ValueError, match="only valid for generated"):
        evaluate_contrastive_study([physical], [*physical_rows, rows[-1]])
    with pytest.raises(ValueError, match="synthetic truth"):
        evaluate_contrastive_study([physical], physical_rows, [truth])
    dev = generated("dev", split="dev", session_id=q.session_id)
    split_rows = rows + cohort(dev)
    split_labels = [truth, synthetic_label(dev)]
    with pytest.raises(ValueError, match="shared between splits"):
        evaluate_contrastive_study([q, dev], split_rows, split_labels)


def test_cli_stdout_file_and_invalid_inputs(tmp_path, capsys):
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
    args = ["--root", str(tmp_path), *files]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    output = tmp_path / "report.json"
    assert main([*args, "--output", str(output)]) == 0
    assert json.loads(output.read_text(encoding="utf-8")) == report
    assert main([*args, "--output", str(output)]) == 2
    error = capsys.readouterr().err
    assert "Cannot write contrastive study report" in error
    assert str(output) in error
    assert json.loads(output.read_text(encoding="utf-8")) == report
    assert main([*args, "--output", str(tmp_path / "queries")]) == 2
    assert main([*args, "--output", str(tmp_path / "missing" / "report.json")]) == 2

    escaped = tmp_path.parent / f"{tmp_path.name}-outside.json"
    assert main([*args, "--output", str(escaped)]) == 2
    assert not escaped.exists()
    link = tmp_path / "symlink"
    link.symlink_to(tmp_path.parent, target_is_directory=True)
    assert main([*args, "--output", str(link / escaped.name)]) == 2
    assert not escaped.exists()
    (tmp_path / "decisions").write_text("{}", encoding="utf-8")
    assert main(args) == 2
    assert "Invalid contrastive study inputs." in capsys.readouterr().err


def test_finite_paired_deltas_remain_valid_json_at_extreme_timings():
    first = manifest("first")
    second = manifest("second")
    rows = [
        decision(first, "baseline", elapsed_ms=1e308),
        decision(first, "local", elapsed_ms=0.0),
        decision(first, "contrastive", elapsed_ms=1e308),
        decision(second, "baseline", elapsed_ms=0.0),
        decision(second, "local", elapsed_ms=1e308),
        decision(second, "contrastive", elapsed_ms=0.0),
    ]
    report = evaluate_contrastive_study([first, second], rows)
    local = report["splits"]["test"]["methods"]["local"]
    context = report["splits"]["test"]["context_veto_comparison"]
    assert local["paired_delta_elapsed_ms_to_baseline"]["p50"] == 0.0
    assert context["paired_delta_elapsed_ms_to_local"]["p50"] == 0.0
    json.dumps(report, allow_nan=False)
