"""Small synthetic contract examples. No device, inference or network traffic."""

import pytest
from pydantic import ValidationError

from venom_module_cooperation_lab.perception import (
    DecisionV1,
    Exposure,
    GroundTruthV1,
    Label,
    ObservationV1,
    RequestV1,
    Stream,
)
from venom_module_cooperation_lab.perception.replay import replay
from venom_module_cooperation_lab.perception.scoring import score, summarize

STREAM = Stream(session_id="s", epoch="e", pipeline_revision="1")
REQUEST = RequestV1(
    version=1,
    episode_id="ep",
    request_id="q",
    target_id="local",
    target_epoch="e",
    streams={"rider": STREAM, "loona": STREAM},
    lost_ms=1000,
    deadline_ms=3000,
    max_frames=3,
    max_cost=5,
    max_age_ms=500,
    reason="lost",
)
VISIBLE = Label(
    from_ms=1000,
    zone="B",
    visible=("loona", "rider"),
    substitution=False,
    resolvable=True,
)
TRUTH = GroundTruthV1(
    version=1,
    episode_id="ep",
    instance_id="target",
    identity_by_origin={"image1": "target"},
    timeline=(VISIBLE,),
    label_source="synthetic",
    disagreement=False,
)


def sample(number=1, source="loona", **changes):
    """Enriched sample after optical calibration, in host monotonic time."""
    exposure = Exposure(
        min_ms=1050,
        max_ms=1070,
        method="optical",
        uncertainty_ms=10,
    )
    fields = dict(
        version=1,
        episode_id="ep",
        source=source,
        session_id="s",
        epoch="e",
        pipeline_revision="1",
        frame_id=f"f{number}",
        origin_id=f"image{number}",
        sequence=number,
        clock="host_monotonic",
        time_kind="publication",
        source_ms=1080,
        age_floor_ms=20,
        received_ms=1090 + 10 * number,
        exposure=exposure,
        quality="good",
        profile="p",
        model_version="m",
        calibration_id="c",
        track_id="t",
        zone="B",
        features={"shape": 0.2},
    )
    return ObservationV1.model_validate(fields | changes)


def action(now, kind, **kwargs):
    return DecisionV1(
        version=1,
        action=kind,
        decided_ms=now,
        cost=1,
        reason="fixture",
        **kwargs,
    )


def identify(now, frame):
    if frame is None:
        return action(now, "ASK")
    return action(
        now + 5,
        "CONFIRM",
        origins=(frame.origin_id,),
        instance_id="target",
        zone="B",
    )


def wait(now, frame):
    return action(now, "WAIT")


def abstain(now, frame):
    return action(now, "ABSTAIN")


@pytest.mark.parametrize("source", ["loona", "rider"])
def test_exports_and_recovery(source):
    raw = sample(
        source=source,
        time_kind="capture" if source == "rider" else "publication",
        exposure=None,
        profile=None,
        model_version=None,
        calibration_id=None,
        track_id=None,
        zone=None,
        features={},
    )
    assert ObservationV1.model_validate_json(raw.model_dump_json()) == raw
    for obj in [REQUEST, TRUTH, identify(1100, raw)]:
        assert type(obj).model_validate_json(obj.model_dump_json()) == obj
    trace = replay(REQUEST, "both", [sample(source=source)], identify)
    row = score(trace, TRUTH)
    assert row.outcome == "recovered"
    assert row.last_seen_team_ms == 1050
    assert row.last_seen_rider_ms == (1050 if source == "rider" else None)
    assert row.decided_ms == 1105
    assert row.cost == 2


@pytest.mark.parametrize(
    "change",
    [
        {"sequence": True},
        {"version": True},
        {"epoch": " "},
        {"quality": "great"},
        {"features": {"x": float("inf")}},
        {"source_ms": -1},
        {"received_ms": 1040},
        {"age_floor_ms": 51},
        {"scene": "secret"},
        {"version": 2},
    ],
)
def test_bad_exports(change):
    with pytest.raises(ValidationError):
        sample(**change)


def test_no_future_or_timing_leak_and_repeatable():
    first = sample()
    future = sample(2, zone="A", source_ms=0)
    expected = replay(REQUEST, "B", [first], identify)
    for frames in [[future, first], [first, sample(2, zone="C")]]:
        assert replay(REQUEST, "B", frames, identify) == expected
    assert summarize({"ep": TRUTH}, {"B"}, [expected])["B"].precision == 1


def test_substitution_conflict_and_no_visibility():
    trace = replay(REQUEST, "B", [sample()], identify)
    substitution = VISIBLE.model_copy(update={"zone": "C", "substitution": True})
    conflict = VISIBLE.model_copy(update={"resolvable": False})
    hidden = conflict.model_copy(update={"visible": ()})
    for label, outcome in [
        (substitution, "wrong"),
        (conflict, "unjustified"),
        (hidden, "unjustified"),
    ]:
        truth = TRUTH.model_copy(update={"timeline": (label,)})
        assert score(trace, truth).outcome == outcome
    unseen = TRUTH.model_copy(update={"timeline": (hidden,)})
    refused = replay(REQUEST, "B", [], abstain)
    summary = summarize({"ep": unseen}, {"B"}, [refused])["B"]
    assert summary.episodes[0].outcome == "abstention"
    assert summary.recovery_rate is None


def test_recheck_at_decision_and_ignore_unavailable_evidence():
    for frame in [
        sample(exposure=None),
        sample(quality="poor"),
        sample(calibration_id=None),
        sample(received_ms=1546),
    ]:
        assert (
            score(replay(REQUEST, "B", [frame], identify), TRUTH).outcome
            == "unjustified"
        )
    changes = VISIBLE.model_copy(update={"from_ms": 1060})
    truth = TRUTH.model_copy(update={"timeline": (VISIBLE, changes)})
    assert (
        score(replay(REQUEST, "B", [sample()], identify), truth).outcome
        == "unjustified"
    )


def test_duplicate_origin_stale_and_foreign_stream_are_not_new_frames():
    first = sample()
    other = [
        sample(2, origin_id=first.origin_id),
        sample(3, epoch="old"),
        sample(4, session_id="other"),
        sample(5, episode_id="other"),
        sample(6, pipeline_revision="old"),
        sample(1, origin_id="different"),
    ]
    trace = replay(REQUEST, "B", [first, *other], wait)
    assert trace.frames == (first,)
    assert score(trace, TRUTH).outcome == "no_decision"


def test_budget_and_cancellation_and_deadline():
    frames = [sample(), sample(2)]
    for changes, delivered in [({"max_frames": 1}, 1), ({"max_cost": 2}, 2)]:
        trace = replay(REQUEST.model_copy(update=changes), "D", frames, wait)
        assert trace.status == "budget"
        assert len(trace.frames) == delivered
    limited = REQUEST.model_copy(update={"max_cost": 1.5})
    assert replay(limited, "D", frames, identify).status == "budget"
    for at in (1099, 1105):
        trace = replay(REQUEST, "D", frames, identify, cancelled_ms=at)
        assert trace.status == "cancelled"
    for at in (3000, 3001):
        trace = replay(REQUEST, "D", [sample(received_ms=at)], identify)
        assert score(trace, TRUTH).outcome == "deadline"


def test_decisions_can_use_exact_budget():
    def confirm_without_cost(now, frame):
        decision = identify(now, frame)
        if frame is not None:
            return decision.model_copy(update={"cost": 0})
        return decision

    limited = REQUEST.model_copy(update={"max_cost": 1})
    trace = replay(limited, "D", [sample()], confirm_without_cost)
    assert trace.status == "CONFIRM"
    assert trace.cost == 1
    assert score(trace, TRUTH).outcome == "recovered"

    def wait_then_abstain(now, frame):
        if frame is not None and frame.origin_id == "image2":
            return abstain(now, frame).model_copy(update={"cost": 0})
        return wait(now, frame)

    limited = REQUEST.model_copy(update={"max_cost": 2})
    trace = replay(limited, "D", [sample(), sample(2)], wait_then_abstain)
    assert trace.status == "ABSTAIN"
    assert trace.cost == 2


def test_initial_decision_without_budgeted_frames_or_cost():
    def free_abstain(now, frame):
        assert frame is None
        return abstain(now, frame).model_copy(update={"cost": 0})

    for limits in (
        {"max_cost": 0},
        {"max_frames": 0},
        {"max_cost": 0, "max_frames": 0},
    ):
        request = REQUEST.model_copy(update=limits)
        trace = replay(request, "D", [sample()], free_abstain)
        assert trace.status == "ABSTAIN"
        assert trace.cost == 0
        assert not trace.frames

    no_frames = REQUEST.model_copy(update={"max_frames": 0})
    trace = replay(no_frames, "D", [sample()], wait)
    assert trace.status == "budget"
    assert len(trace.decisions) == 1
    assert not trace.frames


def test_equal_receipt_times_have_stable_source_order():
    rider = sample(source="rider", origin_id="rider_image", frame_id="rider_frame")
    loona = sample()
    assert rider.received_ms == loona.received_ms
    for frames in ([rider, loona], [loona, rider]):
        trace = replay(REQUEST, "D", frames, wait)
        assert trace.frames == (loona, rider)
        assert replay(REQUEST, "D", frames, identify).frames == (loona,)


def test_fail_closed_on_invalid_trace_or_protocol():
    frames = [sample()]
    with pytest.raises(ValueError, match="second ASK"):
        replay(REQUEST, "D", frames, lambda now, _: action(now, "ASK"))
    with pytest.raises(ValueError, match="non-causal"):
        replay(REQUEST, "D", [], lambda now, _: identify(now, sample()))
    with pytest.raises(ValidationError):
        action(0, "WAIT", zone="C")
    with pytest.raises(ValidationError):
        action(1, "CONFIRM")
    with pytest.raises(ValidationError):
        action(1, "WAIT", origins=("x", "x"))
    with pytest.raises(ValidationError):
        Exposure(min_ms=2, max_ms=1, method="optical", uncertainty_ms=0)
    invalid_request = REQUEST.model_dump() | {"deadline_ms": 1000}
    with pytest.raises(ValidationError):
        RequestV1.model_validate(invalid_request)
    invalid_truth = TRUTH.model_dump() | {"timeline": (VISIBLE, VISIBLE)}
    with pytest.raises(ValidationError):
        GroundTruthV1.model_validate(invalid_truth)
    with pytest.raises(ValueError, match="cover loss"):
        TRUTH.at(900)


def test_require_full_unique_matrix_and_do_not_reward_abstention():
    traces = [replay(REQUEST, name, [], abstain) for name in ("A", "B")]
    for invalid in [traces[:1], traces * 2]:
        with pytest.raises(ValueError):
            summarize({"ep": TRUTH}, {"A", "B"}, invalid)
    for result in summarize({"ep": TRUTH}, {"A", "B"}, traces).values():
        assert result.recovered == 0
        assert result.recovery_rate == 0
        assert result.precision is None
        assert result.episodes[0].outcome == "unnecessary_abstention"


def test_policy_view_isolated_from_recording_and_annotations():
    first = sample()

    def examine(now, frame):
        if frame:
            assert not hasattr(frame, "episode_id")
            assert not hasattr(frame, "session_id")
            frame.features.clear()
        return None

    trace = replay(REQUEST, "A", [first], examine)
    assert trace.status == "no_decision"
    assert first.features == {"shape": 0.2}
    with pytest.raises(ValueError, match="cancellation"):
        replay(REQUEST, "A", [], examine, cancelled_ms=float("nan"))
    unmatched = TRUTH.model_copy(update={"episode_id": "second"})
    with pytest.raises(ValueError, match="unmatched"):
        score(trace, unmatched)
    other = REQUEST.model_copy(update={"deadline_ms": 3001})
    traces = [trace, replay(other, "B", [], examine)]
    with pytest.raises(ValueError, match="inconsistent"):
        summarize({"ep": TRUTH}, {"A", "B"}, traces)


def test_matching_zone_and_name_do_not_prove_identity():
    trace = replay(REQUEST, "both", [sample()], identify)
    for identities in ({}, {"image1": "lookalike"}):
        truth = TRUTH.model_copy(update={"identity_by_origin": identities})
        assert score(trace, truth).outcome == "unjustified"
    for when in (1000, 1090):
        swap = VISIBLE.model_copy(update={"substitution": True, "from_ms": when})
        timeline = (swap,) if when == 1000 else (VISIBLE, swap)
        truth = TRUTH.model_copy(update={"timeline": timeline})
        assert score(trace, truth).outcome == "unjustified"
