"""Regression tests for the V11 bounded region search and truth separation."""

import json

import pytest
from test_perception_paired_roi import OTHER, ROI, TARGET, label, query

from venom_module_cooperation_lab.perception.bounded_roi import (
    BoundedROIDecision,
    evaluate_bounded_roi,
    main,
)
from venom_module_cooperation_lab.perception.paired_roi import CandidateROI


def decision(q, method, selected=None, **updates):
    values = {
        "version": 1,
        "query_id": q.query_id,
        "method": method,
        "candidate_id": selected,
        "status": "supported" if selected else "insufficient_evidence",
        "elapsed_ms": 3.0,
    }
    if method == "automatic":
        values.update(
            planned_hypotheses=50,
            attempted_hypotheses=50,
            search_complete=True,
            elapsed_ms=8.0,
        )
    return BoundedROIDecision(**(values | updates))


def triple(q, detector=None, automatic=None, manual=None, **search):
    annotation = q.annotation_provenance in {"independent_manual", "synthetic"}
    manual_updates = {} if annotation else {"status": "reference_unavailable"}
    return [
        decision(q, "detector", detector),
        decision(q, "automatic", automatic, **search),
        decision(q, "manual", manual, **manual_updates),
    ]


def test_unlabelled_physical_and_synthetic_are_separate():
    physical = query("physical", annotation_provenance="automatic")
    synthetic = query(
        "synthetic",
        data_kind="synthetic",
        annotation_provenance="synthetic",
        reference_source="xiaomi",
        candidate_source="rider",
    )
    report = evaluate_bounded_roi(
        [physical, synthetic],
        triple(physical, automatic="target")
        + triple(synthetic, automatic="target", manual="target"),
        [
            label(physical, provenance="automatic"),
            label(synthetic, provenance="synthetic"),
        ],
    )
    split = report["splits"]["test"]
    assert report["physical_identity_truth_available"] is False
    assert split["physical"] is None
    assert split["synthetic_controls"]["methods"]["automatic"]["counts"]["correct"] == 1
    assert split["unlabelled_diagnostics"]["methods"]["automatic"]["selected"] == 1
    assert (
        split["unlabelled_diagnostics"]["methods"]["manual"]["reference_regions"] == 0
    )
    assert (
        split["unlabelled_diagnostics"]["methods"]["manual"][
            "queries_with_candidate_regions"
        ]
        == 0
    )
    assert split["unlabelled_diagnostics"]["label_visibility"] == [
        {
            "provenance": "automatic",
            "reference_visibility": "visible",
            "target_visibility": "visible",
            "queries": 1,
        }
    ]
    assert len(split["directions"]) == 2
    assert split["directions"][0]["unlabelled_diagnostics"]["queries"] == 1
    assert report["qualification"]["passed"] is False


def test_scored_gain_losses_denominator_and_cost_pair():
    queries = [query(f"q{i}") for i in range(5)]
    decisions = (
        triple(queries[0], automatic="target", manual="target")
        + triple(queries[1], detector="target", manual="target")
        + triple(queries[2], automatic="other")
        + triple(queries[3], automatic="other")
        + triple(
            queries[4],
            status="candidate_unavailable",
            planned_hypotheses=50,
            attempted_hypotheses=25,
            search_complete=False,
        )
    )
    labels = [label(q) for q in queries[:2]] + [
        label(queries[2], "absent"),
        label(queries[3], "ambiguous"),
        label(queries[4], target_candidate_id=None),
    ]
    report = evaluate_bounded_roi(queries, decisions, labels)
    split = report["splits"]["test"]
    score = split["physical"]
    assert score["paired_to_detector"]["automatic"] == {
        "gained": 1,
        "lost": 1,
        "net": 0,
        "gain_rate_present": 0.0,
    }
    assert score["paired_to_detector"]["manual"]["net"] == 1
    assert score["truth_counts"] == {"present": 3, "absent": 1, "ambiguous": 1}
    assert score["methods"]["automatic"]["false_selections"] == 2
    assert score["methods"]["automatic"]["recovery_rate_present"] == pytest.approx(
        1 / 3
    )
    assert score["present_without_candidate"] == 1
    cost = split["physical_diagnostics"]["automatic_search"]
    assert cost["planned_hypotheses"] == 250
    assert cost["attempted_hypotheses"] == 225
    assert cost["coverage"] == 0.9
    assert cost["complete_queries"] == 4
    assert cost["incomplete_queries"] == 1
    assert cost["status_by_completeness"]["complete"]["supported"] == 3
    assert cost["status_by_completeness"]["incomplete"]["candidate_unavailable"] == 1
    assert cost["paired_delta_elapsed_ms"] == {"count": 5, "p50": 5, "p95": 5, "max": 5}
    assert (
        split["sessions"]["s1"]["physical"]["methods"]["automatic"]
        == score["methods"]["automatic"]
    )


def test_physical_qualification_independent_of_oracle_roi_but_requires_dev_truth():
    physical_options = {
        "annotation_provenance": "automatic",
    }
    dev = query("dev", split="dev", session_id="dev-s", **physical_options)
    present = [
        query(f"t{i}", session_id=f"s{i % 3}", **physical_options) for i in range(36)
    ]
    absent = [
        query(f"absent{i}", session_id="s0", **physical_options) for i in range(9)
    ]
    ambiguous = [
        query(f"ambiguous{i}", session_id="s1", **physical_options) for i in range(9)
    ]
    test_queries = [*present, *absent, *ambiguous]
    test_decisions = [
        item for q in present for item in triple(q, automatic="target")
    ] + [item for q in absent + ambiguous for item in triple(q)]
    test_labels = (
        [label(q) for q in present]
        + [label(q, "absent") for q in absent]
        + [label(q, "ambiguous") for q in ambiguous]
    )
    assert not evaluate_bounded_roi(test_queries, test_decisions, test_labels)[
        "qualification"
    ]["passed"]
    queries = [dev, *test_queries]
    decisions = triple(dev, automatic="target") + test_decisions
    labels = [label(dev), *test_labels]
    report = evaluate_bounded_roi(queries, decisions, labels)
    assert report["qualification"]["passed"]
    assert report["qualification"]["automatic_recovery_rate_present"] == 1
    assert report["qualification"]["automatic_false_selections"] == 0
    assert report["qualification"]["net_gain_rate_present"] == 1
    assert report["qualification"]["negative_and_ambiguous_controls"] == 18
    below_minimum = evaluate_bounded_roi(queries[:-1], decisions[:-3], labels[:-1])
    assert below_minimum["qualification"]["negative_and_ambiguous_controls"] == 17
    assert not below_minimum["qualification"]["checks"][
        "at_least_18_negative_and_ambiguous_controls"
    ]
    assert below_minimum["qualification"]["checks"]["negative_and_ambiguous_controls"]
    assert not below_minimum["qualification"]["passed"]
    unlabeled_dev = [label(dev, provenance="automatic"), *test_labels]
    report = evaluate_bounded_roi(queries, decisions, unlabeled_dev)
    assert not report["qualification"]["checks"]["physical_dev_scope_complete"]
    assert not report["qualification"]["passed"]


@pytest.mark.parametrize(
    "updates",
    [
        {"planned_hypotheses": None},
        {"attempted_hypotheses": None},
        {"search_complete": None},
        {"attempted_hypotheses": True},
        {"attempted_hypotheses": 51},
        {"attempted_hypotheses": 101, "planned_hypotheses": 101},
        {"attempted_hypotheses": 49},
        {"planned_hypotheses": 0, "attempted_hypotheses": 0},
        {"search_complete": False},
        {"status": "ambiguous", "candidate_id": "target"},
        {"status": "candidate_missing", "search_complete": False},
        {"status": "candidate_unavailable"},
    ],
)
def test_invalid_automatic_accounting(updates):
    q = query()
    with pytest.raises(ValueError):
        decision(q, "automatic", **updates)


def test_manual_detector_cannot_carry_search_fields():
    q = query()
    with pytest.raises(ValueError, match="only valid"):
        decision(q, "manual", planned_hypotheses=None)
    with pytest.raises(ValueError, match="only valid"):
        decision(q, "detector", search_complete=False)


def test_cohort_validation_and_split_leakage():
    q = query()
    decisions = triple(q)
    with pytest.raises(ValueError, match="duplicate automatic"):
        evaluate_bounded_roi([q], decisions + decisions[1:2])
    with pytest.raises(ValueError, match="coverage differs"):
        evaluate_bounded_roi([q], [decisions[0], decisions[2]])
    other = query("other", annotation_provenance="automatic")
    oracle_decisions = triple(other)[:2] + [decision(other, "manual", "target")]
    with pytest.raises(ValueError, match="independent oracle"):
        evaluate_bounded_roi([other], oracle_decisions)
    outside_decisions = triple(q, automatic="not-in-manifest")
    with pytest.raises(ValueError, match="outside available"):
        evaluate_bounded_roi([q], outside_decisions)
    synthetic_label = label(q, provenance="synthetic")
    with pytest.raises(ValueError, match="synthetic truth"):
        evaluate_bounded_roi([q], decisions, [synthetic_label])
    synthetic = query("m", annotation_provenance="synthetic")
    synthetic_decisions = triple(synthetic)
    with pytest.raises(ValueError, match="synthetic annotations"):
        evaluate_bounded_roi([synthetic], synthetic_decisions)
    dev = query("dev", split="dev")
    mixed_decisions = decisions + triple(dev)
    with pytest.raises(ValueError, match="session_id shared"):
        evaluate_bounded_roi([q, dev], mixed_decisions)


def test_unavailable_candidates_and_zero_attempts():
    q = query("missing", candidates=(), reference_manual_roi=None)
    decisions = [
        decision(q, "detector", status="candidate_missing"),
        decision(
            q,
            "automatic",
            status="candidate_missing",
            planned_hypotheses=0,
            attempted_hypotheses=0,
            search_complete=False,
        ),
        decision(q, "manual", status="reference_unavailable"),
    ]
    cost = evaluate_bounded_roi([q], decisions)["splits"]["test"]["diagnostics"][
        "automatic_search"
    ]
    assert cost["coverage"] is None
    assert cost["incomplete_queries"] == 1
    missing_detector = CandidateROI(
        candidate_id="manual-only", detector_roi=None, manual_roi=ROI
    )
    partial = query("partial", candidates=(TARGET, missing_detector))
    overrun_decisions = triple(partial)
    with pytest.raises(ValueError, match="exceed the available"):
        evaluate_bounded_roi([partial], overrun_decisions)
    incomplete_decisions = triple(
        partial, planned_hypotheses=25, attempted_hypotheses=25
    )
    with pytest.raises(ValueError, match="coverage"):
        evaluate_bounded_roi([partial], incomplete_decisions)
    extra = (
        TARGET,
        OTHER,
        *(
            CandidateROI(candidate_id=f"extra{i}", detector_roi=ROI, manual_roi=ROI)
            for i in range(3)
        ),
    )
    crowded = query("crowded", candidates=extra)
    crowded_decisions = triple(crowded)
    with pytest.raises(ValueError, match="coverage"):
        evaluate_bounded_roi([crowded], crowded_decisions)


def test_cli_roundtrip_and_bad_input(tmp_path, capsys):
    q = query()
    queries = tmp_path / "queries.jsonl"
    decisions = tmp_path / "decisions.jsonl"
    labels = tmp_path / "labels.jsonl"
    queries.write_text(q.model_dump_json() + "\n")
    decisions.write_text(
        "\n".join(d.model_dump_json(exclude_unset=True) for d in triple(q))
    )
    labels.write_text(label(q).model_dump_json() + "\n")
    args = [
        "--root",
        str(tmp_path),
        "--queries",
        str(queries),
        "--decisions",
        str(decisions),
        "--labels",
        str(labels),
    ]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["methods"] == ["detector", "automatic", "manual"]
    assert report["physical_identity_truth_available"]
    assert main(args[:-2]) == 0
    report = json.loads(capsys.readouterr().out)
    assert not report["physical_identity_truth_available"]
    decisions.write_text("{}")
    assert main(args) == 2
    assert "Invalid bounded ROI evaluation inputs." in capsys.readouterr().err
