"""Simulated paired comparisons, with explicit access and accounting checks."""

import pytest
from test_perception import REQUEST, TRUTH, action, identify, sample, wait

from venom_module_cooperation_lab.perception.paired import (
    Episode,
    _observations,
    evaluate,
    run_variant,
)
from venom_module_cooperation_lab.perception.replay import replay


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
