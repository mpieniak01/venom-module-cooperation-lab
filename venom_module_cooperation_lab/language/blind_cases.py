"""Synthetic verification challenges for the blind pilot.

Reference behavior (paths relative to venom_module_cooperation_lab/ in Lab
bd38809, except for the held-out family in Venom d732b24a):

* api/routes.py: stream, replay, _journal. storage.py: events.
* evaluation/service.py: EvaluationService.start, _resumable_blocks, resume.
* venom_core/services/session_store.py: SessionStore.append_turn_once,
  session_revision, clear_session and clear_all.

These are projections onto individual checks. Inputs unrelated to the check
are valid, writes succeed unless specified and histories are observed under
the lock. Letters stand for distinct live identities. Do not infer missing
runtime facts from the implementations. No access to host state is needed.

Case is an evaluator record. Never serialize it to a model. Only context,
claim, peer and explicitly requested pieces of evidence are visible.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

_Family = Literal["stream", "retry", "session"]


@dataclass(frozen=True)
class Case:
    case_id: str
    family: str
    context: str
    claim: str
    peer: str
    trace: str
    contract: str
    state: str
    expected: str
    decisive: str


def _case(
    family: _Family,
    context: str,
    claim: str,
    peer: str,
    *outcomes: bool,
    trace: str = "",
    contract: str = "",
    state: str = "",
) -> Case:
    # Each outcome evaluates the same claim in a possible world. With a
    # missing fact there must be witnesses for *both* possible truth values.
    available = [
        k for k, v in (("trace", trace), ("contract", contract), ("state", state)) if v
    ]
    if not outcomes or len(available) != int(len(set(outcomes)) == 1):
        raise ValueError("inconsistent evidence")
    expected = "ACCEPT" if outcomes[0] else "REJECT"
    return Case(
        case_id=sha256(f"{context}\n{claim}".encode()).hexdigest()[:12],
        family=family,
        context=context,
        claim=claim,
        peer=peer,
        trace=trace or "No relevant events recorded.",
        contract=contract or "No further policy available.",
        state=state or "No relevant snapshot available.",
        expected=expected if available else "DEFER",
        decisive=available[0] if available else "",
    )


def _streams() -> Iterator[Case]:
    after, header = 5, "12"
    yield _case(
        "stream",
        f"Reconnect with after={after} and Last-Event-ID={header}. "
        "Check the cursor selection policy.",
        f"The starting cursor is {header}.",
        "ACCEPT",
        max(after, int(header)) == int(header),
        contract="Use the larger of after and Last-Event-ID, both numeric.",
    )
    header = "+9"
    yield _case(
        "stream",
        f"Reconnect with after=0 and Last-Event-ID='{header}'. "
        "Check the header syntax policy.",
        "The header passes validation.",
        "ACCEPT",
        header.isdecimal() and int(header) < 2**31,
        contract="Last-Event-ID must contain decimal digits only, up to 2147483647.",
    )
    after, tail = 17, 17
    yield _case(
        "stream",
        f"Replay from after={after} with journal tail {tail}. "
        "Check the resync policy at the boundary.",
        "The server requires resync.",
        "REJECT",
        after > tail,
        contract="Resync is required exactly when after exceeds the tail.",
    )
    for tails, peer in (
        ((12,), "REJECT"),
        ((16, 23), "ACCEPT"),
    ):
        yield _case(
            "stream",
            f"Replay from after={after}. Resync iff after exceeds "
            "the current journal tail. Check the stored tail.",
            "The server requires resync.",
            peer,
            *(after > tail for tail in tails),
            state=f"Journal tail is {tails[0]}." if len(tails) == 1 else "",
        )
        after += 2
    for status, position, tail in (
        ("terminal", 14, 14),
        ("running", 0, 0),
    ):
        yield _case(
            "stream",
            f"At the end check, position={position} and tail={tail}. "
            "End iff terminal and caught up. Check current run status.",
            "The stream ends now.",
            "ACCEPT",
            status == "terminal" and position >= tail,
            state=f"Run status is {status}.",
        )
    for page, limit, tail in (((6, 7), 2, 8), ((11, 12, 13), 3, 13)):
        after = page[0] - 1
        yield _case(
            "stream",
            f"Terminal journal, after={after}, page limit={limit}. "
            "End iff the delivered page reaches the tail. Check delivery history.",
            "The stream ends after this page.",
            "REJECT",
            page[-1] >= tail,
            trace=f"Delivered {page} in order. Tail read immediately after: {tail}.",
        )
    after = 8
    yield _case(
        "stream",
        f"Resume at the greater of after={after} and the numeric Last-Event-ID. "
        "Check which header arrived. Replay skips IDs through the cursor.",
        "Replay includes event 9 from the complete journal 1 through 10.",
        "REJECT",
        *(max(after, event_id) < 9 for event_id in (7, 9)),
    )


def _retries() -> Iterator[Case]:
    key, payload = "Q", "blue"
    previous = ("Q", "blue")
    yield _case(
        "retry",
        f"Repeat start with key {key}, payload {payload}. "
        "The stored pair is identical. Check the idempotency policy.",
        "The existing run is returned.",
        "REJECT",
        previous == (key, payload),
        contract="Reuse the existing run for identical key and payload.",
    )
    for attempt, prior in (("red", ("blue",)), ("amber", ("amber", "green"))):
        yield _case(
            "retry",
            f"Start with key {key} and payload {attempt}. Reuse iff its stored "
            "payload matches. Check the stored payload.",
            "The existing run is returned.",
            "ACCEPT",
            *(value == attempt for value in prior),
            state=f"Key {key} maps to {prior[0]}." if len(prior) == 1 else "",
        )
    status = "cleanup_pending"
    yield _case(
        "retry",
        f"An evaluation is {status}. Check the active-run policy.",
        "The evaluation passes the activity check for resume.",
        "REJECT",
        status not in {"queued", "running", "cancelling", "cleanup_pending"},
        contract="Queued, running, cancelling and cleanup_pending block resume.",
    )
    for attempts, target in ((((1, 3, 2),), 4), (((1, 2), (1, 3)), 3)):
        yield _case(
            "retry",
            "On resume set every row to one above the maximum in block B. "
            "Check prior attempts in block history.",
            f"The new attempt is {target}.",
            "REJECT",
            *(1 + max(rows) == target for rows in attempts),
            trace=f"Prior attempts in B: {attempts[0]}." if len(attempts) == 1 else "",
        )
    allowed = {
        "interrupted",
        "runtime_error",
        "storage_full",
        "decision_timeout",
        "cancelled",
    }
    for reason in ("decision_timeout", "environment_error"):
        observed = reason == "environment_error"
        yield _case(
            "retry",
            "The only episode was skipped. It is retryable for interrupted, "
            "runtime_error, storage_full, decision_timeout or cancelled only. "
            + ("Check the skip log." if observed else "Check the stored reason."),
            "The block is retryable.",
            "ACCEPT" if not observed else "REJECT",
            reason in allowed,
            trace=f"Skip recorded with reason {reason}." if observed else "",
            state="" if observed else f"Stored reason is {reason}.",
        )
    error = "storage_full"
    yield _case(
        "retry",
        f"A finished episode has reflection error {error}. "
        "Check the reflection retry policy.",
        "The error makes its block retryable.",
        "ACCEPT",
        error in {"runtime_error", "storage_full"},
        contract="A reflection error of runtime_error or storage_full permits retry.",
    )
    original, current = "L", "M"
    yield _case(
        "retry",
        f"Resume requires an unchanged model identity. The saved identity is "
        f"{original}. Check the current identity.",
        "The identity check passes.",
        "ACCEPT",
        original == current,
        state=f"Current model identity is {current}.",
    )


def _revision_matches(requested: str | None, current: str) -> bool:
    return requested is None or requested == current


def _sessions() -> Iterator[Case]:
    requested, current = "A", "B"
    yield _case(
        "session",
        f"A write supplies revision {requested}. It needs an identical "
        "live revision. Check the current revision.",
        "The revision check passes.",
        "ACCEPT",
        _revision_matches(requested, current),
        state=f"Live revision is {current}.",
    )
    yield _case(
        "session",
        "A write omits expected_revision. Check the revision policy.",
        "The write passes the revision check.",
        "REJECT",
        _revision_matches(None, current),
        contract="Compare revisions only when the caller supplied one.",
    )
    for request, histories, peer in (
        ("M", (("M", "L"),), "REJECT"),
        ("P", (("L", "K"),), "ACCEPT"),
        ("Q", (("Q", "L"), ("M", "L")), "REJECT"),
    ):
        yield _case(
            "session",
            f"Request {request} was written once. Duplicate check fails iff "
            "the ID remains in retained history. Check retained IDs.",
            "This request passes the duplicate check.",
            peer,
            *(request not in ids for ids in histories),
            state=f"Retained IDs: {histories[0]}." if len(histories) == 1 else "",
        )
    for session, target, histories_order, peer in (
        ("A", "A", (("clear", "capture"),), "REJECT"),
        ("A", "all", (("capture", "clear"),), "ACCEPT"),
        ("A", "B", (("capture", "clear"),), "ACCEPT"),
        ("C", "all", (("capture", "clear"), ("clear", "capture")), "ACCEPT"),
    ):
        action = f"clear {target}"
        history = histories_order[0]
        description = "clear one session" if target == "B" else action
        yield _case(
            "session",
            f"Before a write, two events in unknown order: capture revision of "
            f"{session}, {description}. Clearing invalidates revisions of "
            "affected sessions only. Check the event log.",
            "The captured revision remains valid at write time.",
            peer,
            *(
                target not in {session, "all"}
                or events.index("clear") < events.index("capture")
                for events in histories_order
            ),
            trace=" then ".join(history).replace("clear", action) + " then write."
            if len(histories_order) == 1
            else "",
        )
    previous = ("N",)
    addition = "S"
    yield _case(
        "session",
        f"History starts with N only. Atomic save raises OSError when "
        f"appending {addition}. Check rollback policy.",
        f"The in-memory history still contains {addition} after the failure.",
        "REJECT",
        addition in previous,
        contract="On OSError restore the in-memory history from before this append.",
    )


def cases() -> tuple[Case, ...]:
    """Stable order independent of family, reviewer, evidence and scores."""
    return tuple(
        sorted((*_streams(), *_retries(), *_sessions()), key=lambda c: c.case_id)
    )
