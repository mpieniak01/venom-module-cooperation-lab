"""Simulated paired comparisons, with explicit access and accounting checks."""

import json

import pytest
from test_perception import REQUEST, TRUTH, action, identify, sample, wait

from venom_module_cooperation_lab.perception import GroundTruthV1, RequestV1
from venom_module_cooperation_lab.perception.identity import (
    IdentityDecision,
    IdentityEvidence,
    IdentityLabel,
    IdentityQuery,
    evaluate_identity,
    evaluate_observability,
)
from venom_module_cooperation_lab.perception.identity import (
    main as identity_main,
)
from venom_module_cooperation_lab.perception.paired import (
    Episode,
    _observations,
    evaluate,
    run_variant,
)
from venom_module_cooperation_lab.perception.replay import replay
from venom_module_cooperation_lab.perception.scoring import score, summarize


def episode(rider=(), loona=(), **kwargs):
    return Episode(request=REQUEST, truth=TRUTH, rider=rider, loona=loona, **kwargs)


def factory(request):
    assert request.lost_ms == 1000
    assert not hasattr(request, "truth")
    return identify


class Forbidden:
    def __iter__(self):
        raise AssertionError("accessed restricted Loona recording")


def test_no_loona_read_without_permission():
    source = episode(rider=(sample(source="rider"),))
    guarded = source.model_copy(update={"loona": Forbidden()})
    assert run_variant(guarded, "A", factory).score.outcome == "recovered"
    limited = run_variant(guarded, "C", factory, loona_limit=0)
    assert limited.score.outcome == "recovered"
    with pytest.raises(RuntimeError, match="before ASK"):
        list(_observations(guarded, "C", [], 3))
    for options, outcome in [
        ({"ask_cost": 6}, "budget"),
        ({"ask_ms": 2001}, "deadline"),
    ]:
        run = run_variant(guarded, "C", factory, **options)
        assert run.score.outcome == outcome
        assert run.calls[0].decision.action == "ASK"
        assert not run.trace.frames
    aborted = guarded.model_copy(update={"cancelled_ms": 1000})
    assert run_variant(aborted, "C", factory).calls == ()


def test_same_seed_and_no_leakage_across_variants():
    requests = []

    def fresh(request):
        requests.append(request)
        request.streams.clear()
        return identify

    case = episode(loona=(sample(),))
    report = evaluate(case, fresh, ask_ms=100, ask_cost=0.5)
    assert len({id(r) for r in requests}) == 3
    assert report.measurement == "simulated_metadata"
    assert report.deltas["B-A"].recovery == 1
    assert report.deltas["C-B"].recovery == -1
    assert report.deltas["C-B"].recovery_ms is None
    assert report.deltas["C-B"].cost == -0.5
    assert report.runs["C"].trace.frames == ()
    assert report.runs["C"].calls[0].execution_ms == 100
    assert report == evaluate(case, factory, ask_ms=100, ask_cost=0.5)


def test_timing_and_cost_including_nonterminal_calls_and_refusals():
    case = episode(
        rider=(sample(2, "rider"),),
        loona=(sample(),),
    )

    def judge(now, frame):
        if frame.source == "loona":
            return action(now + 22, "WAIT")
        return action(now + 4, "ABSTAIN")

    run = run_variant(case, "C", lambda _: judge, ask_ms=10, ask_cost=0.25)
    assert run.score.cost == 2.25
    assert run.score.decided_ms == 1126
    assert run.score.outcome == "unnecessary_abstention"
    assert [call.decision.reason for call in run.calls] == [
        "immediate_on_loss",
        "fixture",
        "fixture",
    ]
    assert [call.availability_ms for call in run.calls] == [0, 100, 110]
    assert [call.queued_ms for call in run.calls] == [0, 0, 12]
    assert [call.execution_ms for call in run.calls] == [10, 22, 4]
    assert sum(c.decision.cost for c in run.calls) == run.trace.cost


def test_cap_counts_only_eligible_unique_loona_images_and_allows_rider():
    case = episode(
        rider=(sample(6, "rider"),),
        loona=(
            sample(1, epoch="old"),
            sample(2),
            sample(3, origin_id="image2"),
            sample(4),
            sample(5),
        ),
    )
    report = evaluate(case, lambda _: wait, loona_limit=2)
    assert [c.origin_id for c in report.runs["C"].calls] == [
        None,
        "image2",
        "image4",
        "image6",
    ]
    assert [c.origin_id for c in report.runs["B"].calls] == [
        "image2",
        "image4",
        "image5",
    ]
    assert report.runs["B"].score.outcome == "budget"
    assert report.runs["C"].score.outcome == "no_decision"


def test_reordering_and_counterfactual_copies_preserve_source_and_labels():
    truth = TRUTH.model_copy(
        update={
            "identity_by_origin": {"image1": "target", "image2": "target"},
        }
    )
    case = episode(loona=(sample(),), rider=(sample(2, "rider"),)).model_copy(
        update={"truth": truth}
    )
    original = evaluate(case, factory)
    assert original.deltas["B-A"].recovery_ms == -10
    child = case.perturb("fault", delay_ms=20, duplicate=True)
    assert child.loona[0].age_floor_ms == 40
    assert child.loona[0].source_ms == 1080
    assert child.loona[0].exposure == case.loona[0].exposure
    assert len(child.loona) == 2
    assert child.truth.episode_id == child.rider[0].episode_id == "fault"
    report = evaluate(child, factory)
    assert report.parent_id == "ep"
    assert report.deltas["B-A"].recovery_ms == 0
    assert report.runs["B"].calls[0].source == "rider"
    assert len(run_variant(child, "B", lambda _: wait).calls) == 2
    assert evaluate(case, factory) == original


def test_late_call_is_charged_and_unknown_age_stays_unknown():
    source = episode(loona=(sample(age_floor_ms=None),))
    child = source.perturb("late", delay_ms=1899)
    assert child.loona[0].age_floor_ms is None
    run = run_variant(child, "B", factory)
    assert run.score.outcome == "deadline"
    assert run.score.cost == 1
    assert run.calls[0].decision.decided_ms == 3004
    assert run.score.last_seen_team_ms is None


def test_rejects_misrouting_and_invalid_parameters():
    case = episode(loona=(sample(),))
    wrong_source = sample()
    with pytest.raises(ValueError, match="misrouted"):
        episode(rider=(wrong_source,))
    with pytest.raises(ValueError, match="parent"):
        case.perturb("ep", duplicate=True)
    with pytest.raises(ValueError, match="fault"):
        case.perturb("copy")
    with pytest.raises(ValueError, match="delay"):
        case.perturb("copy", delay_ms=-1)
    with pytest.raises(ValueError, match="variant"):
        run_variant(case, "unknown", factory)
    with pytest.raises(ValueError, match="ASK"):
        evaluate(case, factory, ask_ms=-1)
    with pytest.raises(ValueError, match="limit"):
        evaluate(case, factory, loona_limit=-1)
    with pytest.raises(ValueError, match="limit"):
        replay(REQUEST, "B", [], wait, loona_limit=True)
    with pytest.raises(ValueError, match="acquisition"):
        evaluate(case, lambda _: lambda now, frame: action(now, "ASK"))


def test_full_window_excludes_pre_loss_copies_late_and_cancelled_frames():
    before = sample(1, received_ms=999, exposure=None)
    frames = (
        before,
        sample(2, origin_id="image1"),
        sample(3),
        sample(3),
        sample(4, received_ms=3000),
        sample(5, received_ms=3001),
    )
    case = episode(loona=frames)
    report = evaluate(case, factory, loona_unit_cost=0.25)
    assert report.runs["B"].score.outcome == "recovered"
    assert report.runs["B"].score.cost == 1
    assert len(report.runs["B"].calls) == 1
    assert report.monitoring_b.frames == 3
    assert report.monitoring_b.cost == 0.75
    assert report.monitoring_b.after_decision_frames == 2
    assert report.monitoring_b.after_decision_cost == 0.5
    cancelled = evaluate(episode(loona=frames, cancelled_ms=1120), factory)
    assert cancelled.monitoring_b.frames == 1
    assert cancelled.monitoring_b.cost is None
    with pytest.raises(ValueError, match="unit cost"):
        evaluate(case, factory, loona_unit_cost=-1)


def test_opt_in_deadline_refusal_only_after_no_decision():
    def judge(now, frame):
        if frame is None:
            return action(now, "ABSTAIN").model_copy(update={"cost": 0})
        return wait(now, frame)

    case = episode(loona=(sample(),))
    assert run_variant(case, "B", lambda _: judge).score.outcome == "no_decision"
    report = evaluate(case, lambda _: judge, finalize_at_deadline=True)
    for run in report.runs.values():
        assert run.score.outcome == "unnecessary_abstention"
        assert run.score.decided_ms == REQUEST.deadline_ms
        assert run.calls[-1].decision.cost == 0
    with pytest.raises(ValueError, match="ABSTAIN"):
        evaluate(case, lambda _: wait, finalize_at_deadline=True)
    success = run_variant(case, "B", factory, finalize_at_deadline=True)
    assert success.score.outcome == "recovered"
    assert len(success.calls) == 1


def xiaomi_episode(*frames, rider=()):
    streams = dict(REQUEST.streams)
    streams["xiaomi"] = streams.pop("loona")
    label = TRUTH.timeline[0].model_copy(update={"visible": ("rider", "xiaomi")})
    return Episode(
        request=RequestV1.model_validate(REQUEST.model_dump() | {"streams": streams}),
        rider=rider,
        xiaomi=frames,
        truth=GroundTruthV1.model_validate(TRUTH.model_dump() | {"timeline": (label,)}),
    )


def test_partner_wire_and_paired_results():
    old = episode(loona=(sample(),))
    assert "xiaomi" not in old.model_dump()
    assert Episode.model_validate_json(old.model_dump_json()) == old
    assert evaluate(old, factory, loona_limit=0, loona_unit_cost=2) == evaluate(
        old, factory, partner_limit=0, partner_unit_cost=2
    )
    case = xiaomi_episode(sample(source="xiaomi"), sample(2, "xiaomi"))
    assert "loona" not in case.model_dump_json()
    assert Episode.model_validate_json(case.model_dump_json()) == case
    result = evaluate(case, factory, partner_unit_cost=2)
    assert result.partner == "xiaomi"
    assert result.deltas["B-A"].recovery == result.deltas["C-A"].recovery == 1
    assert result.runs["A"].calls == ()
    assert [c.source for c in result.runs["C"].calls] == [None, "xiaomi"]
    assert result.monitoring_b.cost == 4
    assert result.monitoring_b.after_decision_cost == 2
    delayed = case.perturb("fault", delay_ms=110, duplicate=True)
    assert delayed.partner == "xiaomi"
    assert len(delayed.xiaomi) == 4
    assert delayed.xiaomi[0].age_floor_ms == 130
    assert delayed.xiaomi[0].exposure == case.xiaomi[0].exposure
    assert delayed.xiaomi[0].source == "xiaomi"
    assert (
        evaluate(delayed, factory).monitoring_b == evaluate(case, factory).monitoring_b
    )


def test_replay_caps_unique_partner_arrivals_only_and_keeps_tie_order():
    first = sample(source="xiaomi")
    rider = sample(source="rider", origin_id="r")
    later = sample(2, "xiaomi")
    case = xiaomi_episode(first, first, later, rider=(rider,))
    foreign = sample(origin_id="foreign")
    trace = replay(
        case.request, "both", [rider, foreign, first, later], wait, partner_limit=1
    )
    assert trace.frames == (first, rider)
    runs = evaluate(case, lambda _: wait, partner_limit=1).runs
    assert runs["B"].trace.frames == (first, rider, later)
    assert runs["C"].trace.frames == (first, rider)
    assert run_variant(case, "C", factory, ask_ms=100).trace.frames == (rider,)
    guarded = case.model_copy(update={"xiaomi": Forbidden()})
    assert run_variant(guarded, "C", factory, partner_limit=0).trace.frames == (rider,)
    assert run_variant(guarded, "A", factory).trace.frames == (rider,)


def test_reject_ambiguous_source_settings_and_timestamps():
    case = xiaomi_episode()
    old = episode()
    assert case.xiaomi == ()
    for params in ({"loona_limit": 1}, {"loona_unit_cost": 1}):
        with pytest.raises(ValueError, match="conflicts"):
            evaluate(case, factory, **params)
    with pytest.raises(ValueError, match="conflicts"):
        evaluate(old, factory, partner_limit=2, loona_limit=2)
    with pytest.raises(ValueError, match="limit"):
        evaluate(case, factory, partner_limit=True)
    for fields in ({"time_kind": "capture"}, {"clock": "device"}):
        with pytest.raises(ValueError, match="publication"):
            sample(source="xiaomi", **fields)
    with pytest.raises(ValueError, match="misrouted"):
        xiaomi_episode(sample())
    missing_partner = case.model_dump() | {"xiaomi": None}
    with pytest.raises(ValueError, match="missing partner"):
        Episode.model_validate(missing_partner)
    extra_partner = case.model_dump() | {"loona": ()}
    with pytest.raises(ValueError, match="selected partner"):
        Episode.model_validate(extra_partner)
    mixed = REQUEST.model_dump() | {"streams": REQUEST.streams | case.request.streams}
    with pytest.raises(ValueError, match="only one partner"):
        RequestV1.model_validate(mixed)
    rider = RequestV1.model_validate(
        REQUEST.model_dump() | {"streams": {"rider": REQUEST.streams["rider"]}}
    )
    assert rider.partner is None
    single_stream = case.model_dump() | {"request": rider}
    with pytest.raises(ValueError, match="two stream"):
        Episode.model_validate(single_stream)


def test_labels_and_study_must_match_the_selected_partner():
    case = xiaomi_episode()
    foreign_truth = case.model_dump() | {"truth": TRUTH}
    with pytest.raises(ValueError, match="visibility"):
        Episode.model_validate(foreign_truth)
    trace = replay(case.request, "A", [], wait)
    with pytest.raises(ValueError, match="visibility"):
        score(trace, TRUTH)
    label = case.truth.timeline[0]
    later_label = label.model_copy(update={"from_ms": 1500})
    mixed = TRUTH.model_dump() | {"timeline": (*TRUTH.timeline, later_label)}
    with pytest.raises(ValueError, match="mixed partners"):
        GroundTruthV1.model_validate(mixed)
    repeated_label = label.model_copy(update={"visible": ("xiaomi", "xiaomi")})
    repeated = TRUTH.model_dump() | {"timeline": (repeated_label,)}
    with pytest.raises(ValueError, match="repeated camera"):
        GroundTruthV1.model_validate(repeated)
    second = REQUEST.model_copy(update={"episode_id": "other"})
    truths = {
        "ep": case.truth,
        "other": TRUTH.model_copy(update={"episode_id": "other"}),
    }
    second_trace = replay(second, "A", [], wait)
    with pytest.raises(ValueError, match="mixed partners"):
        summarize(truths, {"A"}, [trace, second_trace])
    limits = case.request.model_copy(update={"max_frames": 5})
    limited_trace = replay(limits, "B", [], wait)
    with pytest.raises(ValueError, match="inconsistent"):
        summarize({"ep": case.truth}, {"A", "B"}, [trace, limited_trace])


def test_xiaomi_publication_bounds_exposure_and_reception():
    for changes in (
        {"source_ms": None},
        {"source_ms": 1069},
        {"source_ms": 1101},
        {"source_ms": 1101, "exposure": None},
    ):
        with pytest.raises(ValueError, match="publication"):
            sample(source="xiaomi", **changes)
    for timestamp in (1070, 1100):
        assert sample(source="xiaomi", source_ms=timestamp).source_ms == timestamp
    assert sample(source="xiaomi", exposure=None, source_ms=None).exposure is None
    assert sample(source="loona", source_ms=None).source_ms is None


def _identity_inputs():
    queries = [
        IdentityQuery(
            version=1,
            query_id=f"q{i}",
            session_id="s1" if i <= 3 else "s2",
            split="test",
            reference_origin_id=f"origin{i}",
            candidate_ids=("a", "b"),
        )
        for i in range(1, 7)
    ]
    labels = [
        IdentityLabel(
            version=1, query_id=f"q{i}", truth=truth, target_candidate_id=target
        )
        for i, (truth, target) in enumerate(
            [
                ("present", "a"),
                ("present", "b"),
                ("absent", None),
                ("ambiguous", "a"),
                ("present", None),
                ("present", "b"),
            ],
            start=1,
        )
    ]
    decisions = [
        IdentityDecision(
            version=1, query_id=f"q{i}", method=method, candidate_id=candidate
        )
        for method, selections in (
            ("I0", ("a", "a", None, None, "a", "b")),
            ("I1", ("a", "b", "b", "a", None)),
            ("I2", (None, "b", None, None, None, "b")),
        )
        for i, candidate in enumerate(selections, start=1)
    ]
    return queries, decisions, labels


def test_identity_counts_all_queries_and_paired_sessions():
    queries, decisions, labels = _identity_inputs()
    report = evaluate_identity(queries, decisions, labels)
    overall = report["overall"]
    assert report["split"] == "test"
    assert overall["queries"] == 6
    assert overall["truth_counts"] == {"present": 4, "absent": 1, "ambiguous": 1}
    assert overall["present_without_candidate"] == 1
    assert not overall["complete"]
    i1 = overall["methods"]["I1"]
    assert i1["counts"] == {
        "correct": 2,
        "wrong": 1,
        "unjustified": 1,
        "abstain": 1,
        "missing": 1,
    }
    assert i1["counts_by_truth"] == {
        "present": {
            "correct": 2,
            "wrong": 0,
            "unjustified": 0,
            "abstain": 1,
            "missing": 1,
        },
        "absent": {
            "correct": 0,
            "wrong": 1,
            "unjustified": 0,
            "abstain": 0,
            "missing": 0,
        },
        "ambiguous": {
            "correct": 0,
            "wrong": 0,
            "unjustified": 1,
            "abstain": 0,
            "missing": 0,
        },
    }
    assert i1["necessary_abstain"] == 1
    assert i1["unnecessary_abstain"] == 0
    assert overall["methods"]["I2"]["necessary_abstain"] == 3
    assert overall["methods"]["I2"]["unnecessary_abstain"] == 1
    assert i1["correct_rate_all"] == pytest.approx(2 / 6)
    assert i1["recovery_rate_present"] == 0.5
    assert i1["precision"] == 0.5
    assert i1["false_selections"] == 2
    assert not i1["complete"]
    assert overall["methods"]["I0"]["complete"]
    assert overall["paired_to_I0"]["I1"] == {
        "gained": 1,
        "lost": 1,
        "net": 0,
        "gain_rate_all": 0,
        "gain_rate_present": 0,
        "complete_pairs": 5,
        "missing_pairs": 1,
    }
    assert overall["paired_to_I0"]["I2"]["net"] == 0
    s1, s2 = report["sessions"]["s1"], report["sessions"]["s2"]
    assert s1["queries"] == s2["queries"] == 3
    assert s1["present_without_candidate"] == 0
    assert s2["present_without_candidate"] == 1
    assert s1["complete"]
    assert not s2["complete"]
    assert s1["paired_to_I0"]["I1"]["gain_rate_all"] == pytest.approx(1 / 3)
    assert s2["paired_to_I0"]["I1"]["gain_rate_all"] == pytest.approx(-1 / 3)
    assert s1["paired_to_I0"]["I1"]["gain_rate_present"] == 0.5
    assert s2["paired_to_I0"]["I1"]["gain_rate_present"] == -0.5


def test_identity_optional_methods_absent_only_and_fixed_split():
    query = IdentityQuery(
        version=1,
        query_id="never-seen",
        session_id="s",
        split="dev",
        reference_origin_id="ref",
        candidate_ids=(),
    )
    label = IdentityLabel(
        version=1,
        query_id=query.query_id,
        truth="absent",
        target_candidate_id=None,
    )
    report = evaluate_identity([query], [], [label], ("I0", "I1", "I2", "I3"))
    assert report["split"] == "dev"
    assert report["overall"]["methods"]["I3"]["counts"]["missing"] == 1
    assert report["overall"]["methods"]["I3"]["precision"] is None
    assert report["overall"]["methods"]["I3"]["recovery_rate_present"] is None
    assert report["overall"]["paired_to_I0"]["I3"]["missing_pairs"] == 1
    assert report["overall"]["paired_to_I0"]["I3"]["gain_rate_present"] is None
    assert report["overall"]["present_without_candidate"] == 0
    assert report["overall"]["methods"]["I3"]["necessary_abstain"] == 0


def test_identity_rejects_mismatch_and_duplicate_records():
    queries, decisions, labels = _identity_inputs()
    for bad_queries, bad_decisions, bad_labels, message in (
        ([], decisions, labels, "empty query"),
        (queries + queries[:1], decisions, labels, "duplicate query ID"),
        (queries, decisions + decisions[:1], labels, "duplicate method"),
        (queries, decisions, labels + labels[:1], "duplicate query ID"),
        (queries, decisions, labels[:-1], "label coverage"),
        (
            queries,
            decisions,
            labels[:-1] + [labels[-1].model_copy(update={"query_id": "extra"})],
            "label coverage",
        ),
        (
            queries,
            decisions + [decisions[0].model_copy(update={"query_id": "extra"})],
            labels,
            "outside manifest",
        ),
        (
            queries,
            decisions + [decisions[0].model_copy(update={"method": "I3"})],
            labels,
            "outside manifest",
        ),
        (
            queries,
            [decisions[0].model_copy(update={"candidate_id": "extra"})],
            labels,
            "decision candidate",
        ),
        (
            queries,
            decisions,
            [labels[0].model_copy(update={"target_candidate_id": "extra"})]
            + labels[1:],
            "label candidate",
        ),
        (
            queries[:-1] + [queries[-1].model_copy(update={"split": "dev"})],
            decisions,
            labels,
            "mixed query splits",
        ),
    ):
        with pytest.raises(ValueError, match=message):
            evaluate_identity(bad_queries, bad_decisions, bad_labels)
    for methods in (("I1",), ("I0", "I0"), ("I0", "I7")):
        with pytest.raises(ValueError, match="invalid methods"):
            evaluate_identity(queries, decisions, labels, methods)


def test_identity_records_keep_labels_separate():
    queries, decisions, labels = _identity_inputs()
    duplicate = queries[0].model_dump() | {"candidate_ids": ("a", "a")}
    with pytest.raises(ValueError, match="duplicate candidate"):
        IdentityQuery.model_validate(duplicate)
    for record in (queries[0], decisions[0]):
        model = type(record)
        labeled = record.model_dump() | {"truth": "present"}
        with pytest.raises(ValueError, match="Extra inputs"):
            model.model_validate(labeled)
    contradictory = labels[0].model_dump() | {"truth": "absent"}
    with pytest.raises(ValueError, match="absent query has a target"):
        IdentityLabel.model_validate(contradictory)


def test_identity_cli_separate_jsonl_and_invalid_input(tmp_path, capsys, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    inputs = _identity_inputs()
    args = []
    for name, records in zip(("queries", "decisions", "labels"), inputs, strict=True):
        path = tmp_path / f"{name}.jsonl"
        path.write_text(
            "\n".join(record.model_dump_json() for record in records) + "\n\n"
        )
        args.extend([f"--{name}", str(path)])
    assert identity_main(args) == 2
    assert capsys.readouterr().err.strip() == "Invalid identity evaluation inputs."
    args.extend(["--root", str(tmp_path)])
    assert identity_main(args) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["overall"]["queries"] == 6
    assert not captured.err
    (tmp_path / "labels.jsonl").write_text("private malformed data")
    assert identity_main(args) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert captured.err.strip() == "Invalid identity evaluation inputs."
    (tmp_path / "labels.jsonl").unlink()
    assert identity_main(args) == 2

    valid_labels = tmp_path / "valid-labels.jsonl"
    valid_labels.write_text("\n".join(label.model_dump_json() for label in inputs[2]))
    (tmp_path / "labels.jsonl").symlink_to(valid_labels)
    assert identity_main(args) == 2
    assert capsys.readouterr().out == ""


def _evidence_inputs():
    queries, decisions, labels = _identity_inputs()
    queries[4] = queries[4].model_copy(update={"candidate_ids": ()})
    decisions = [
        decision
        for decision in decisions
        if decision.method == "I0" and decision.query_id != "q5"
    ]
    selections = (("q1", "a"), ("q2", "b"), ("q3", None), ("q4", None), ("q5", None))
    decisions.extend(
        IdentityDecision(version=1, query_id=query, method="I4", candidate_id=candidate)
        for query, candidate in selections
    )
    evidence = [
        IdentityEvidence(
            version=1, query_id=query, method="I4", status=status, elapsed_ms=cost
        )
        for query, status, cost in (
            ("q1", "supported", 2),
            ("q2", "supported", 8),
            ("q3", "candidate_unavailable", None),
            ("q4", "ambiguous", 4),
            ("q5", "candidate_missing", 1),
            ("q6", "reference_unavailable", 3),
        )
    ]
    evidence.append(
        IdentityEvidence(
            version=1,
            query_id="q3",
            method="I0",
            status="insufficient_evidence",
            elapsed_ms=0,
        )
    )
    return queries, decisions, labels, evidence


def test_v09_diagnostic_observability_and_labeled_i4():
    queries, decisions, labels, evidence = _evidence_inputs()
    methods = ("I0", "I4")
    report = evaluate_observability(queries, decisions, evidence, methods)
    assert report["physical_identity_truth_available"] is False
    assert set(report) == {
        "version",
        "split",
        "physical_identity_truth_available",
        "observability",
    }
    overall = report["observability"]["overall"]
    assert overall["queries"] == 6
    assert overall["queries_without_candidates"] == 1
    i4 = overall["methods"]["I4"]
    assert i4 == {
        "status_counts": {
            "reference_unavailable": 1,
            "candidate_missing": 1,
            "candidate_unavailable": 1,
            "insufficient_evidence": 0,
            "ambiguous": 1,
            "supported": 2,
        },
        "missing_evidence": 0,
        "missing_decisions": 1,
        "selected": 2,
        "abstained": 3,
        "timing_missing": 1,
        "elapsed_ms": {"count": 5, "p50": 3, "p95": 8, "max": 8},
        "complete": False,
    }
    i0 = overall["methods"]["I0"]
    assert i0["missing_evidence"] == 5
    assert i0["status_counts"]["insufficient_evidence"] == 1
    assert i0["elapsed_ms"] == {"count": 1, "p50": 0, "p95": 0, "max": 0}
    assert report["observability"]["sessions"]["s1"]["methods"]["I4"]["complete"]
    assert not report["observability"]["sessions"]["s2"]["methods"]["I4"]["complete"]
    truth = evaluate_identity(queries, decisions, labels, methods)
    assert truth["overall"]["methods"]["I4"]["counts"]["correct"] == 2
    assert truth["overall"]["paired_to_I0"]["I4"]["missing_pairs"] == 2
    assert truth["overall"]["paired_to_I0"]["I4"]["gained"] == 1
    assert truth["overall"]["paired_to_I0"]["I4"]["lost"] == 1


def test_v09_evidence_rejects_mismatches_and_missing_timing():
    queries, decisions, _, evidence = _evidence_inputs()
    methods = ("I0", "I4")
    for rows, message in (
        (evidence + evidence[:1], "duplicate method evidence"),
        ([evidence[0].model_copy(update={"query_id": "extra"})], "outside manifest"),
        ([evidence[0].model_copy(update={"method": "I3"})], "outside manifest"),
        ([evidence[0].model_copy(update={"status": "candidate_missing"})], "nonempty"),
        (
            [evidence[4].model_copy(update={"status": "supported"})],
            "requires a candidate",
        ),
        (
            [evidence[0].model_copy(update={"status": "ambiguous"})],
            "differs from decision",
        ),
        (
            [evidence[2].model_copy(update={"status": "supported"})],
            "differs from decision",
        ),
    ):
        with pytest.raises(ValueError, match=message):
            evaluate_observability(queries, decisions, rows, methods)
    for value in (-1, float("nan"), float("inf"), "3"):
        bad_timing = evidence[0].model_dump() | {"elapsed_ms": value}
        with pytest.raises(ValueError):
            IdentityEvidence.model_validate(bad_timing)
    labeled_evidence = evidence[0].model_dump() | {"truth": "present"}
    with pytest.raises(ValueError, match="Extra inputs"):
        IdentityEvidence.model_validate(labeled_evidence)
    empty = evaluate_observability(queries, [], [], methods)
    i4 = empty["observability"]["overall"]["methods"]["I4"]
    assert i4["timing_missing"] == 6
    assert i4["elapsed_ms"] == {"count": 0, "p50": None, "p95": None, "max": None}
    assert i4["missing_decisions"] == i4["missing_evidence"] == 6


def test_v09_elapsed_nearest_rank_for_twenty_queries():
    queries = [
        IdentityQuery(
            version=1,
            query_id=f"q{i}",
            session_id="s",
            split="test",
            reference_origin_id=f"ref{i}",
            candidate_ids=(),
        )
        for i in range(1, 21)
    ]
    evidence = [
        IdentityEvidence(
            version=1,
            query_id=query.query_id,
            method="I0",
            status="candidate_missing",
            elapsed_ms=elapsed,
        )
        for elapsed, query in enumerate(queries, start=1)
    ]
    report = evaluate_observability(queries, [], evidence, ("I0",))
    elapsed = report["observability"]["overall"]["methods"]["I0"]["elapsed_ms"]
    assert elapsed == {"count": 20, "p50": 10.5, "p95": 19, "max": 20}


def test_v09_cli_evidence_with_or_without_labels(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    queries, decisions, labels, evidence = _evidence_inputs()
    for name, rows in zip(
        ("queries", "decisions", "labels", "evidence"),
        (queries, decisions, labels, evidence),
        strict=True,
    ):
        (tmp_path / f"{name}.jsonl").write_text(
            "\n".join(record.model_dump_json() for record in rows)
        )
    args = [
        "--queries",
        "queries.jsonl",
        "--decisions",
        "decisions.jsonl",
        "--methods",
        "I0",
        "I4",
    ]
    assert identity_main(args) == 2
    assert capsys.readouterr().err.strip() == "Invalid identity evaluation inputs."
    labels_arg = ["--labels", "labels.jsonl"]
    evidence_arg = ["--evidence", "evidence.jsonl"]
    assert identity_main(args + evidence_arg) == 0
    diagnostic = json.loads(capsys.readouterr().out)
    assert diagnostic["physical_identity_truth_available"] is False
    assert identity_main(args + labels_arg) == 0
    labeled = json.loads(capsys.readouterr().out)
    assert "observability" not in labeled
    assert identity_main(args + evidence_arg + labels_arg) == 0
    combined = json.loads(capsys.readouterr().out)
    assert combined["physical_identity_truth_available"] is True
    assert combined["observability"] == diagnostic["observability"]
    assert combined["overall"] == labeled["overall"]
    assert combined["sessions"] == labeled["sessions"]
