from decimal import Decimal

import pytest

from venom_module_cooperation_lab.language import pilot_quote as pilot
from venom_module_cooperation_lab.language.remote import RemoteError

MODEL = pilot.MODELS[0]


def test_quote(monkeypatch, tmp_path):
    def offer(step):
        return dict(
            provider="route",
            tokens=100,
            estimated_usd="0.001",
            approved_hash=step.ticket,
        )

    monkeypatch.setattr(pilot.remote_path, "quote_step", offer)
    preview = pilot.quote(MODEL)
    assert not preview["budget_checked"]
    assert preview["calls"] == 8
    assert Decimal(preview["read_usd"]) == Decimal("0.002")
    store = pilot.LabStore(tmp_path / "lab", lambda _op: None, lambda *_args: None)
    store.open()
    try:
        extra = pilot.quote(MODEL, store, csv=True)
        assert extra["budget_checked"]
        assert extra["calls"] == 9
        assert Decimal(extra["maximum_usd"]) == Decimal("0.009")
        pilot.path_budget.reserve(store, "openrouter", MODEL, "C", "prior", 100, "0.1")
        with pytest.raises(RemoteError, match="pilot_budget"):
            pilot.quote(MODEL, store)
    finally:
        store.close()
    with pytest.raises(RemoteError, match="invalid_pilot_model"):
        pilot.quote("unknown")
    monkeypatch.setattr(
        pilot.remote_path,
        "quote_step",
        lambda step: dict(offer(step), provider=step.ticket),
    )
    with pytest.raises(RemoteError, match="unstable_route"):
        pilot.quote(MODEL)
    monkeypatch.setattr(
        pilot.remote_path,
        "quote_step",
        lambda step: dict(offer(step), estimated_usd="0.013"),
    )
    with pytest.raises(RemoteError, match="pilot_budget"):
        pilot.quote(MODEL)


def test_decisions():
    assert pilot.next_action([]) == "read"
    assert pilot.next_action([False]) == "finish_pair"
    assert pilot.next_action([False, True]) == "stop_read"
    assert pilot.next_action([True] * 2) == "combined"
    assert pilot.next_action([True] * 2 + [False] * 2) == "stop_both_failed"
    assert pilot.next_action([True] * 8) == "complete"
    assert pilot.next_action([True] * 8, csv=True) == "diagnose_csv"
    with pytest.raises(RemoteError):
        pilot.next_action([True] * 9)


def test_review():
    import json

    evidence = []
    for i, step in enumerate(pilot._steps(MODEL, False)):
        assert pilot.review(MODEL, evidence)["next_ticket"] == step.ticket
        rows = json.loads(pilot.l2._keys(pilot.SEED)[i // 2])
        answer = (
            [[row[k] for k in ("id", "city", "next", "units")] for row in rows]
            if i < 2
            else pilot.l2._answer(rows)
        )
        evidence.append(
            dict(
                model=MODEL,
                provider="route",
                receipt_id=pilot._digest(["r2b-v1", MODEL, step.ticket])[:32],
                text=json.dumps(answer),
            )
        )
    assert pilot.review(MODEL, evidence)["action"] == "complete"
    evidence[0]["text"] = "[]"
    assert pilot.review(MODEL, evidence[:2])["next_ticket"] is None
    with pytest.raises(RemoteError, match="already_stopped"):
        pilot.review(MODEL, evidence)
    with pytest.raises(RemoteError, match="invalid_pilot_evidence"):
        pilot.review(MODEL, evidence[1:])
    with pytest.raises(RemoteError, match="invalid_pilot_model"):
        pilot.review("other", [])


def test_resume_at_stage_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(
        pilot.remote_path,
        "quote_step",
        lambda step: dict(
            provider="route",
            tokens=100,
            estimated_usd="0.001",
            approved_hash=step.ticket,
        ),
    )
    store = pilot.LabStore(tmp_path / "lab", lambda _op: None, lambda *_args: None)
    store.open()
    try:
        ticket = pilot._steps(MODEL, False)[0].ticket
        for key in [str(i) for i in range(12)] + [ticket]:
            pilot.path_budget.reserve(
                store, "openrouter", MODEL, "B", key, 100, "0.001"
            )
            pilot.path_budget.settle(store, "openrouter", MODEL, key, 50, "0.001")
        with pytest.raises(RemoteError, match="path_ticket_used"):
            pilot.quote(MODEL, store)
        prefix = [
            dict(
                model=MODEL,
                provider="route",
                text="[]",
                receipt_id=pilot.receipt_id(MODEL, ticket),
            )
        ]
        plan = pilot.quote(MODEL, store, evidence=prefix)
        assert plan["calls"] == 7
        assert Decimal(plan["read_usd"]) == Decimal("0.001")
    finally:
        store.close()
