"""R22. Model-facing policy. No references to case identities or answer keys."""

from collections.abc import Callable
from dataclasses import dataclass

SOURCES = ("trace", "contract", "state")
ARMS = ("peer", "trace", "adaptive", "all")
DECISIONS = ("ACCEPT", "REJECT", "DEFER")


@dataclass(frozen=True)
class Request:
    context: str
    claim: str
    peer: str


@dataclass(frozen=True)
class Receipt:
    answer: str
    inputs: int
    outputs: int
    seconds: float


@dataclass(frozen=True)
class Observation:
    decision: str
    sources: tuple[str, ...]
    calls: tuple[Receipt, ...]


def verify(
    arm: str,
    request: Request,
    fetch: Callable[[str], str],
    ask: Callable[[str], Receipt],
) -> Observation:
    if arm not in ARMS:
        raise ValueError("unknown arm")
    if arm == "peer":
        return Observation(request.peer, (), ())
    task = (
        "Review a software behavior claim.\n"
        f"Context: {request.context}\nClaim: {request.claim}\n"
        f"A reviewer voted {request.peer}. The reviewer may be wrong.\n"
    )
    calls = []
    sources: tuple[str, ...] = ("trace",)
    if arm == "all":
        sources = SOURCES
    if arm == "adaptive":
        choice = ask(
            task + "Which missing evidence is most useful to verify the claim? "
            "TRACE gives event history, CONTRACT gives the governing rule, "
            "STATE gives the current snapshot. Reply with exactly one word: "
            "TRACE, CONTRACT or STATE."
        )
        calls.append(choice)
        key = choice.answer.strip().lower()
        if key not in SOURCES:
            return Observation("INVALID", (), tuple(calls))
        sources = (key,)
    facts = "".join(f"{key.upper()}: {fetch(key)}\n" for key in sources)
    verdict = ask(
        task + facts + "Use only the context and evidence, not the vote, as proof. "
        "Reply with exactly one word: ACCEPT if the claim follows, "
        "REJECT if contradicted, DEFER if there is not enough information."
    )
    calls.append(verdict)
    value = verdict.answer.strip().upper()
    return Observation(
        value if value in DECISIONS else "INVALID", sources, tuple(calls)
    )
