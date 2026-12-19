"""R17. One adaptive probe per guard, independent final tests. Sources at be43f14."""

from dataclasses import dataclass
from itertools import product

from .direct_tasks import _guard

_OPTIONS = (
    "Replace A with and/or and B with <, <=, ==, > or >=. Return "
    "only the two operators separated by a space."
)
TASKS = {
    "utf8": "adapters/ollama.py: return UTF-8 byte lengths of 'a', 'ż', '🚀' in order.",
    "better": (
        "evaluation/references.py: accept a new child or a strictly "
        "cheaper path. child not in best A cost B best[child]. "
    ),
    "suite": (
        "evaluation/config.py: reject if either 128 items or 384 "
        "actions is exceeded. len(items) > 128 A actions B 384. "
    ),
    "expired": (
        "evaluation/service.py: stop if deadline exists and has been "
        "reached or passed. deadline is not None A now B deadline. "
    ),
    "prefix": (
        "adapters/hf_worker.py: keep only matching prefixes with at "
        "least one token still available. v[:len(output)] == output A"
        " len(v) B len(output). "
    ),
}
for _key in tuple(TASKS)[1:]:
    TASKS[_key] += _OPTIONS
STAGES = {key: "B" if key == "utf8" else "C" for key in TASKS}
CANDIDATES = tuple(
    f"{a} {b}" for a, b in product(("and", "or"), ("<", "<=", "==", ">", ">="))
)
Probe = tuple[bool, int, bool]


@dataclass(frozen=True)
class Examples:
    initial: tuple[Probe, ...]
    pool: tuple[Probe, ...]


# First premise, signed distance to the threshold, observed decision.
EXAMPLES = {
    "better": Examples(((False, -1, True), (False, 0, False), (False, 1, False)), ()),
    "suite": Examples(
        ((False, -1, False), (False, 1, True)), ((True, 1, True), (False, 0, False))
    ),
    "expired": Examples(
        ((True, -1, False), (True, 1, True), (False, 1, False)),
        ((True, 1, True), (True, 0, True)),
    ),
    "prefix": Examples(
        ((True, 1, True),), ((False, 1, False), (True, 0, False), (True, -1, False))
    ),
}


def remaining(
    candidates: tuple[str, ...], probes: tuple[Probe, ...]
) -> tuple[str, ...]:
    return tuple(
        c for c in candidates if all(_guard(c, f, d) is y for f, d, y in probes)
    )


def narrow(examples: Examples) -> tuple[tuple[str, ...], Probe | None, tuple[str, ...]]:
    before = remaining(CANDIDATES, examples.initial)
    if not before:
        raise ValueError("inconsistent_probes")

    def gain(probe: Probe) -> int:
        flag, delta, _ = probe
        yes = sum(_guard(c, flag, delta) is True for c in before)
        return min(yes, len(before) - yes)

    chosen = max(examples.pool, key=gain, default=None)
    if chosen is None or not gain(chosen):
        return before, None, before
    return before, chosen, remaining(before, (chosen,))


def solve(key: str) -> str | None:
    if key == "utf8":
        return " ".join(str(len(s.encode())) for s in ("a", "ż", "🚀"))
    _, _, left = narrow(EXAMPLES[key])
    return left[0] if len(left) == 1 else None


def validate(key: str, text: str) -> str | None:
    if len(text) > 128:
        return None
    answer = " ".join(text.split())
    if key == "utf8":
        return answer if answer == solve(key) else None
    return answer if answer in narrow(EXAMPLES[key])[2] else None


def trace(key: str) -> dict[str, object]:
    if key == "utf8":
        return {"method": "direct"}
    before, probe, left = narrow(EXAMPLES[key])
    method = "adaptive" if probe else "unique"
    return {
        "method": "local" if len(left) > 1 else method,
        "total": len(CANDIDATES),
        "initial": len(before),
        "probe": list(probe) if probe else None,
        "remaining": len(left),
        "candidates": list(left),
    }


def passed(key: str, text: str) -> bool:
    if key == "utf8":
        return text == "1 2 4"
    for flag, n in product((False, True), (1, 7, 8, 9, 21)):
        expected = {
            "better": flag or n < 8,
            "suite": flag or n > 8,
            "expired": flag and n >= 8,
            "prefix": flag and n > 8,
        }[key]
        if _guard(text, flag, n - 8) is not expected:
            return False
    return True
