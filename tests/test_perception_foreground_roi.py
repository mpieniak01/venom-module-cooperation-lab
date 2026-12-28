"""Regression tests for foreground-aware replay evidence and independent truth."""

import json

import pytest
from test_perception_bounded_roi import decision, triple
from test_perception_paired_roi import OTHER, ROI, TARGET, label, query

from venom_module_cooperation_lab.perception.foreground_roi import (
    ChannelDiagnostic,
    ForegroundCandidate,
    ForegroundDecision,
    ForegroundQuery,
    evaluate_foreground_roi,
    main,
)
from venom_module_cooperation_lab.perception.paired_roi import CandidateROI


def manifest(key="q", *, stratum="standard", **updates):
    return ForegroundQuery(
        **query(key, **updates).model_dump(),
        control_stratum=stratum,
    )


def candidate(candidate_id, *, supported=False, source="estimated_grabcut"):
    mode = source if source in {"bbox_proxy", "unavailable"} else "provided_mask"
    return ForegroundCandidate(
        candidate_id=candidate_id,
        status="proposal_supported" if supported else "abstain",
        reason="single_supported_region" if supported else "no_supported_region",
        mask_mode=mode,
        mask_source=source,
        foreground=ChannelDiagnostic(
            status="proposal_supported" if supported else "abstain",
            planned_hypotheses=25,
            attempted_hypotheses=25,
        ),
        background=ChannelDiagnostic(
            status="proposal_supported",
            planned_hypotheses=25,
            attempted_hypotheses=25,
        ),
    )


def foreground(q, selected=None, *, source="estimated_grabcut", **updates):
    evidence = tuple(
        candidate(
            item.candidate_id, supported=selected == item.candidate_id, source=source
        )
        for item in q.candidates
    )
    mode = source if source in {"bbox_proxy", "unavailable"} else "provided_mask"
    values = {
        "version": 1,
        "query_id": q.query_id,
        "method": "foreground",
        "candidate_id": selected,
        "status": "supported" if selected else "insufficient_evidence",
        "reason": "single_supported_candidate"
        if selected
        else "no_supported_candidate",
        "elapsed_ms": 12.0,
        "planned_hypotheses": 50 * len(evidence),
        "attempted_hypotheses": 50 * len(evidence),
        "search_complete": True,
        "reference_mask_mode": mode,
        "reference_mask_source": source,
        "candidates": evidence,
        "margin": 0.1,
    }
    return ForegroundDecision(**(values | updates))


def missing(q, status="reference_unavailable"):
    return ForegroundDecision(
        version=1,
        query_id=q.query_id,
        method="foreground",
        candidate_id=None,
        status=status,
        reason=status,
        elapsed_ms=None,
        planned_hypotheses=0,
        attempted_hypotheses=0,
        search_complete=False,
        reference_mask_mode="unavailable",
        reference_mask_source="unavailable",
        candidates=(),
    )


def test_paired_strata_and_mask_provenance_separate_oracle():
    options = {"data_kind": "synthetic", "annotation_provenance": "synthetic"}
    present = manifest("p", stratum="changed_background_same_object", **options)
    absent = manifest("n", stratum="shared_background_different_object", **options)
    physical = manifest("physical", annotation_provenance="automatic")
    queries = [present, absent, physical]
    baseline = (
        triple(present, automatic=None)
        + triple(absent, automatic="target")
        + triple(physical, automatic="target")
    )
    primary = [
        foreground(present, "target"),
        foreground(absent),
        foreground(physical, source="bbox_proxy"),
    ]
    oracle = [
        foreground(present, "target", source="generator_oracle"),
        foreground(absent, "other", source="generator_oracle"),
        missing(physical),
    ]
    labels = [
        label(present, provenance="synthetic"),
        label(absent, "absent", provenance="synthetic"),
        label(physical, provenance="automatic"),
    ]
    report = evaluate_foreground_roi(queries, baseline, primary, labels, oracle)
    assert report["methods"] == (
        "detector",
        "automatic",
        "manual",
        "foreground",
        "foreground_oracle",
    )
    assert not report["physical_identity_truth_available"]
    assert not report["qualification"]["passed"]
    split = report["splits"]["test"]
    assert split["physical"] is None
    assert split["unlabelled_diagnostics"]["methods"]["foreground"]["selected"] == 0
    score = split["synthetic_controls"]
    assert score["paired_to_automatic"]["foreground"] == {
        "gained": 1,
        "lost": 0,
        "net": 1,
        "gain_rate_present": 1.0,
        "false_selections_removed": 1,
        "false_selections_added": 0,
    }
    assert score["methods"]["foreground"]["false_selections"] == 0
    assert score["methods"]["foreground_oracle"]["false_selections"] == 1
    control = split["control_strata"]["shared_background_different_object"]
    assert (
        control["synthetic_controls"]["methods"]["automatic"]["false_selections"] == 1
    )
    cost = split["diagnostics"]["foreground_search"]
    assert cost["planned_hypotheses"] == cost["attempted_hypotheses"] == 300
    assert cost["foreground_attempted"] == cost["background_attempted"] == 150
    assert cost["reference_mask_sources"] == {"estimated_grabcut": 2, "bbox_proxy": 1}
    assert cost["candidate_mask_modes"] == {"provided_mask": 4, "bbox_proxy": 2}
    assert cost["margin"]["p50"] == 0.1
    assert cost["paired_delta_elapsed_ms_to_automatic"]["p95"] == 4.0
    assert split["diagnostics"]["foreground_oracle_search"][
        "reference_mask_sources"
    ] == {"generator_oracle": 2, "unavailable": 1}


def test_false_added_and_recovery_loss_are_paired_to_i5():
    present = manifest("present")
    absent = manifest("absent")
    queries = [present, absent]
    baseline = triple(present, automatic="target") + triple(absent)
    result = evaluate_foreground_roi(
        queries,
        baseline,
        [foreground(present), foreground(absent, "other")],
        [label(present), label(absent, "absent")],
    )
    comparison = result["splits"]["test"]["physical"]["paired_to_automatic"][
        "foreground"
    ]
    assert comparison == {
        "gained": 0,
        "lost": 1,
        "net": -1,
        "gain_rate_present": -1.0,
        "false_selections_removed": 0,
        "false_selections_added": 1,
    }
    assert result["physical_identity_truth_available"] is True


@pytest.mark.parametrize(
    "updates",
    [
        {"planned_hypotheses": 201, "attempted_hypotheses": 201},
        {"attempted_hypotheses": 99},
        {"planned_hypotheses": 99},
        {"search_complete": False},
        {"status": "candidate_missing", "search_complete": False},
        {"status": "ambiguous", "candidate_id": "target"},
        {
            "reference_mask_mode": "bbox_proxy",
            "reference_mask_source": "bbox_proxy",
            "selected": "target",
        },
        {"reference_mask_source": "unavailable"},
        {"reference_mask_mode": "unavailable"},
        {"candidates": ()},
    ],
)
def test_invalid_foreground_accounting(updates):
    q = manifest()
    with pytest.raises(ValueError):
        foreground(q, **updates)


def test_channel_and_candidate_validation():
    with pytest.raises(ValueError, match="exceeded"):
        ChannelDiagnostic(
            status="abstain", planned_hypotheses=1, attempted_hypotheses=2
        )
    with pytest.raises(ValueError, match="requires attempted"):
        ChannelDiagnostic(
            status="proposal_supported", planned_hypotheses=0, attempted_hypotheses=0
        )
    with pytest.raises(ValueError, match="provided foreground evidence"):
        candidate("target", supported=True, source="bbox_proxy")
    diagnostic = candidate("target")
    values = diagnostic.model_dump() | {"status": "proposal_supported"}
    with pytest.raises(ValueError, match="provided foreground evidence"):
        ForegroundCandidate(**values)


def test_foreground_selection_requires_unique_evaluated_support():
    q = manifest()
    evidence = (candidate("target", supported=True), candidate("other", supported=True))
    with pytest.raises(ValueError, match="unique"):
        foreground(q, "target", candidates=evidence)
    evidence = (candidate("target", supported=True), candidate("other"))
    with pytest.raises(ValueError, match="unique"):
        foreground(q, "other", candidates=evidence)
    proxy = candidate("other", source="bbox_proxy")
    with pytest.raises(ValueError, match="unique"):
        foreground(q, "target", candidates=(evidence[0], proxy))
    unresolved = evidence[1].model_copy(
        update={
            "foreground": evidence[1].foreground.model_copy(
                update={"status": "unavailable"}
            )
        }
    )
    with pytest.raises(ValueError, match="unique"):
        foreground(q, "target", candidates=(evidence[0], unresolved))
    invalid = evidence[1].model_copy(update={"status": "ambiguous"})
    with pytest.raises(ValueError, match="unique"):
        foreground(q, "target", candidates=(evidence[0], invalid))
    unavailable = evidence[1].model_copy(update={"status": "unavailable"})
    with pytest.raises(ValueError, match="omitted candidate work"):
        foreground(q, "target", candidates=(evidence[0], unavailable))
    with pytest.raises(ValueError, match="duplicate"):
        foreground(q, candidates=(evidence[1], evidence[1]))


def test_complete_search_requires_foreground_attempt_for_every_candidate():
    q = manifest()
    empty_channel = ChannelDiagnostic(
        status="abstain", planned_hypotheses=0, attempted_hypotheses=0
    )
    competitor = candidate("other").model_copy(
        update={"foreground": empty_channel, "background": empty_channel}
    )
    evidence = (candidate("target", supported=True), competitor)
    accounting = {
        "candidates": evidence,
        "planned_hypotheses": 50,
        "attempted_hypotheses": 50,
    }
    with pytest.raises(ValueError, match="omitted candidate work"):
        foreground(q, "target", **accounting)
    incomplete = foreground(
        q, status="candidate_unavailable", search_complete=False, **accounting
    )
    assert incomplete.candidate_id is None
    assert incomplete.attempted_hypotheses == 50


def test_manifest_and_oracle_validation():
    q = manifest()
    baseline = triple(q)
    valid = foreground(q)
    with pytest.raises(ValueError, match="coverage"):
        evaluate_foreground_roi([q], baseline, [valid, valid])
    with pytest.raises(ValueError, match="coverage"):
        evaluate_foreground_roi([q], baseline, [])
    outside = foreground(q, candidates=(candidate("unknown"), candidate("other")))
    with pytest.raises(ValueError, match="outside"):
        evaluate_foreground_roi([q], baseline, [outside])
    half = foreground(
        q,
        candidates=(candidate("target"),),
        attempted_hypotheses=50,
        planned_hypotheses=50,
    )
    with pytest.raises(ValueError, match="full cohort"):
        evaluate_foreground_roi([q], baseline, [half])
    leaked = foreground(q, source="independent_manual")
    with pytest.raises(ValueError, match="cannot use oracle"):
        evaluate_foreground_roi([q], baseline, [leaked])
    wrong_oracle = foreground(q, source="generator_oracle")
    with pytest.raises(ValueError, match="oracle mask source"):
        evaluate_foreground_roi([q], baseline, [valid], oracle=[wrong_oracle])
    no_annotation = manifest("auto", annotation_provenance="automatic")
    automatic = triple(no_annotation)
    automatic_primary = foreground(no_annotation)
    oracle = foreground(no_annotation, source="independent_manual")
    with pytest.raises(ValueError, match="independently sourced"):
        evaluate_foreground_roi(
            [no_annotation], automatic, [automatic_primary], oracle=[oracle]
        )
    accepted = evaluate_foreground_roi(
        [q], baseline, [valid], oracle=[leaked], labels=[label(q)]
    )
    assert "foreground_oracle" in accepted["methods"]


def test_incomplete_search_and_missing_candidates():
    q = manifest("empty", candidates=(), reference_manual_roi=None)
    baseline = [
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
    report = evaluate_foreground_roi(
        [q], baseline, [missing(q, status="candidate_missing")]
    )
    search = report["splits"]["test"]["diagnostics"]["foreground_search"]
    assert search["coverage"] is None
    assert search["incomplete_queries"] == 1
    assert search["margin"]["count"] == 0
    with pytest.raises(ValueError, match="search requires"):
        foreground(
            q, status="candidate_missing", planned_hypotheses=50, search_complete=False
        )
    extra = tuple(
        CandidateROI(candidate_id=f"extra{i}", detector_roi=ROI, manual_roi=ROI)
        for i in range(3)
    )
    crowded = manifest("crowded", candidates=(TARGET, OTHER, *extra))
    rejected = foreground(
        crowded,
        reason="candidate_count_out_of_bounds",
        status="candidate_unavailable",
        planned_hypotheses=250,
        attempted_hypotheses=0,
        candidates=(),
        search_complete=False,
    )
    decisions = triple(
        crowded,
        status="candidate_unavailable",
        planned_hypotheses=125,
        attempted_hypotheses=0,
        search_complete=False,
    )
    report = evaluate_foreground_roi([crowded], decisions, [rejected])
    assert report["splits"]["test"]["diagnostics"]["foreground_search"]["coverage"] == 0


def test_cli_roundtrip(tmp_path, capsys):
    q = manifest()
    paths = {
        name: tmp_path / f"{name}.jsonl"
        for name in ("queries", "decisions", "foreground", "oracle", "labels")
    }
    models = {
        "queries": [q],
        "decisions": triple(q),
        "foreground": [foreground(q)],
        "oracle": [foreground(q, source="independent_manual")],
        "labels": [label(q)],
    }
    args = ["--root", str(tmp_path)]
    for name, path in paths.items():
        path.write_text(
            "\n".join(
                model.model_dump_json(exclude_unset=True) for model in models[name]
            )
        )
        args.extend([f"--{name}", str(path)])
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["methods"][-1] == "foreground_oracle"
    assert result["physical_identity_truth_available"]
    assert main(args[:-4]) == 0
    assert not json.loads(capsys.readouterr().out)["physical_identity_truth_available"]
    paths["foreground"].write_text("{}")
    assert main(args) == 2
    assert "Invalid foreground ROI evaluation inputs." in capsys.readouterr().err


def test_planned_count_cannot_hide_unattempted_work():
    q = manifest()
    diagnostic = candidate("target")
    data = diagnostic.model_dump()
    data["foreground"]["attempted_hypotheses"] = 0
    data["background"]["attempted_hypotheses"] = 0
    data["background"]["status"] = "unavailable"
    incomplete = ForegroundCandidate(**data)
    with pytest.raises(ValueError, match="planned count below"):
        foreground(
            q,
            planned_hypotheses=0,
            attempted_hypotheses=0,
            candidates=(incomplete,),
            status="candidate_unavailable",
            search_complete=False,
        )


def test_physical_qualification_uses_primary_not_i5_or_oracle():
    options = {"annotation_provenance": "independent_manual"}
    dev = manifest("dev", split="dev", session_id="dev-s", **options)
    present = [manifest(f"p{i}", session_id=f"s{i % 3}", **options) for i in range(36)]
    absent = [manifest(f"n{i}", session_id="s0", **options) for i in range(9)]
    ambiguous = [manifest(f"a{i}", session_id="s1", **options) for i in range(9)]
    queries = [dev, *present, *absent, *ambiguous]
    baseline = [item for q in queries for item in triple(q)]
    labels = (
        [label(dev), *(label(q) for q in present)]
        + [label(q, "absent") for q in absent]
        + [label(q, "ambiguous") for q in ambiguous]
    )
    foreground_decisions = [
        foreground(
            q,
            "target" if q in present or q == dev else None,
            source="semantic_segformer",
        )
        for q in queries
    ]
    oracle = [
        foreground(q, "target" if q in present else None, source="independent_manual")
        for q in queries
    ]
    passed = evaluate_foreground_roi(
        queries, baseline, foreground_decisions, labels, oracle
    )["qualification"]
    assert passed["passed"]
    assert passed["foreground_recovery_rate_present"] == 1
    assert passed["foreground_false_selections"] == 0
    failed = evaluate_foreground_roi(
        queries, baseline, [foreground(q) for q in queries], labels, oracle
    )["qualification"]
    assert not failed["passed"]
    assert failed["foreground_recovery_rate_present"] == 0
