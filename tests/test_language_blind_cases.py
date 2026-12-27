"""Check consistency of the generated challenge without loading a model."""

from collections import Counter
from dataclasses import FrozenInstanceError, replace

import pytest

from venom_module_cooperation_lab.language.blind_cases import _case, cases


def test_reproducible_opaque_cases() -> None:
    batch = cases()
    assert len(batch) == len({row.case_id for row in batch}) == 30
    assert len({(row.context, row.claim) for row in batch}) == 30
    assert batch == cases()
    with pytest.raises(FrozenInstanceError):
        setattr(batch[0], "expected", "other")  # noqa: B010
    for row in batch:
        visible = " ".join((row.context, row.claim, row.trace, row.contract, row.state))
        assert row.case_id not in visible
        assert not {"ACCEPT", "REJECT", "DEFER"} & set(visible.upper().split())
        changed = replace(row, peer="REJECT" if row.peer == "ACCEPT" else "ACCEPT")
        assert changed.expected == row.expected


@pytest.mark.parametrize("family", ["stream", "retry", "session"])
def test_balance_and_evidence(family: str) -> None:
    rows = [c for c in cases() if c.family == family]
    for peer in ("ACCEPT", "REJECT"):
        assert Counter(c.expected for c in rows if c.peer == peer) == {
            "ACCEPT": 2,
            "REJECT": 2,
            "DEFER": 1,
        }
    sources = {"state", "trace", "contract"}
    assert all(sum(c.decisive == s for c in rows) >= 2 for s in sources)
    for row in rows:
        available = {s for s in sources if not getattr(row, s).startswith("No ")}
        if row.expected == "DEFER":
            assert not row.decisive
            assert not available
        else:
            assert available == {row.decisive}


def test_missing_evidence_must_allow_both_outcomes() -> None:
    for outcomes in ((), (False,), (True, True)):
        with pytest.raises(ValueError, match="inconsistent evidence"):
            _case("stream", "x", "y", "ACCEPT", *outcomes)
    with pytest.raises(ValueError, match="inconsistent evidence"):
        _case("stream", "x", "y", "ACCEPT", True, False, trace="events")


def test_reference_boundaries() -> None:
    batch = cases()
    equal = next(c for c in batch if "journal tail 17" in c.context)
    assert equal.expected == "REJECT"
    skipped = [c for c in batch if "was skipped" in c.context]
    assert len(skipped) == 2
    for row in skipped:
        assert (row.expected == "ACCEPT") == ("decision_timeout" in row.state)
    for row in batch:
        if row.claim.startswith("The captured revision") and row.trace.startswith(
            "capture"
        ):
            assert (row.expected == "ACCEPT") == ("clear B" in row.trace)
