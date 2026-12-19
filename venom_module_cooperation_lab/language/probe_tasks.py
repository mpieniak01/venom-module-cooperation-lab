"""R18. Paired budgets over reachable inputs to reduced guards at be43f14."""

from dataclasses import dataclass
from itertools import product

from .direct_tasks import _guard
from .search_tasks import CANDIDATES, Probe, remaining

TASKS = {
    "memory_pair": (
        "evaluation/actions.py: map a JSON array to cards only for a memory "
        "game with exactly two entries. game == 'memory' A len(action) B 2."
    ),
    "cache_ttl": (
        "catalog.py: reuse an existing snapshot only if refresh was not forced "
        "and age is strictly below 30 seconds. (not force) A age B 30."
    ),
    "message_size": (
        "adapters/base.py: reject a string message on invalid role or more "
        "than 16384 UTF-8 bytes. invalid_role A len(content.encode()) B 16384."
    ),
    "context_size": (
        "adapters/base.py: reject a nonempty history if the last role is not "
        "user or total UTF-8 bytes exceed 16384. last_role != 'user' A total B 16384."
    ),
    "token_length": (
        "adapters/rwkv_tokenizer.py: reject a nonempty token if it is not bytes "
        "or its length differs from the declared size. "
        "(not isinstance(token, bytes)) A len(token) B declared."
    ),
}
for _key in TASKS:
    TASKS[_key] += (
        " Replace A with and/or and B with <, <=, ==, !=, > or >=. "
        "Return only the two operators separated by a space."
    )
STAGES = dict.fromkeys(TASKS, "C")
_THRESHOLDS = {
    "memory_pair": 2,
    "cache_ttl": 30,
    "message_size": 16384,
    "context_size": 16384,
    "token_length": 4,
}
# Seed inputs (first predicate, distance from threshold). Both arms see these.
_SEEDS = {
    "memory_pair": ((True, -1), (True, 0), (True, 1)),
    "cache_ttl": ((True, -1), (True, 1)),
    "message_size": ((False, 0), (True, -1)),
    "context_size": ((True, 1),),
    "token_length": ((False, -1), (False, 1)),
}
_INPUTS = tuple(product((False, True), (-1, 0, 1)))


def _other(key: str, flag: bool, n: int) -> bool:
    if key == "context_size":
        messages = [
            ("assistant", "a"),
            ("assistant" if flag else "user", "a" * (n - 1)),
        ]
        result = (
            messages[-1][0] != "user"
            or sum(len(s.encode()) for _, s in messages) > 16384
        )
    else:
        token = list(range(n)) if flag else bytes(n)
        result = not isinstance(token, bytes) or len(token) != 4
    return result


def _observe(key: str, flag: bool, delta: int) -> Probe:
    """Construct legal inputs before recording a label. No model code runs."""
    n = _THRESHOLDS[key] + delta
    if key == "memory_pair":
        game = "memory" if flag else "nim"
        action = list(range(n))
        result = game == "memory" and len(action) == 2
    elif key == "cache_ttl":
        force = not flag
        result = not force and n < 30
    elif key == "message_size":
        role = "unknown" if flag else "user"
        result = (
            role not in {"system", "user", "assistant"}
            or len(("a" * n).encode()) > 16384
        )
    else:
        result = _other(key, flag, n)
    return flag, delta, result


@dataclass(frozen=True)
class Search:
    seed: tuple[Probe, ...]
    initial: int
    probes: tuple[Probe, ...]
    left: tuple[str, ...]


def _search(key: str, limit: int) -> Search:
    if type(limit) is not int or limit not in (1, 2):
        raise ValueError("invalid_probe_limit")
    seed = tuple(_observe(key, *row) for row in _SEEDS[key])
    left = remaining(CANDIDATES, seed)
    initial = len(left)
    probes: list[Probe] = []

    def gain(row: tuple[bool, int]) -> int:
        yes = sum(_guard(c, *row) is True for c in left)
        return min(yes, len(left) - yes)

    while len(left) > 1 and len(probes) < limit:
        chosen = max(_INPUTS, key=gain)
        if not gain(chosen):
            break
        probe = _observe(key, *chosen)
        probes.append(probe)
        left = remaining(left, (probe,))
    return Search(seed, initial, tuple(probes), left)


def solve(key: str, limit: int = 1) -> str | None:
    left = _search(key, limit).left
    return left[0] if len(left) == 1 else None


def trace(key: str, limit: int = 1) -> dict[str, object]:
    result = _search(key, limit)
    if not result.left:
        method = "missing"
    elif len(result.left) > 1:
        method = "ambiguous"
    else:
        method = "adaptive" if result.probes else "unique"
    return {
        "method": method,
        "total": len(CANDIDATES),
        "initial": result.initial,
        "remaining": len(result.left),
        "probes": [list(p) for p in result.probes],
        "seed": [list(p) for p in result.seed],
        "candidates": list(result.left),
    }


def _matches(answer: str, rows: tuple[Probe, ...]) -> bool:
    # Search deliberately omits !=. The model may supply it independently.
    if answer in ("or !=", "and !="):
        return all(
            ((f or d != 0) if answer == "or !=" else (f and d != 0)) is y
            for f, d, y in rows
        )
    return bool(remaining((answer,), rows))


def validate(key: str, text: str, limit: int = 1) -> str | None:
    if len(text) > 128:
        return None
    answer = " ".join(text.split())
    result = _search(key, limit)
    return answer if _matches(answer, result.seed + result.probes) else None


def passed(key: str, text: str) -> bool:
    """Independent truth tables for false/true premise and below/equal/above."""
    table = {
        "memory_pair": "000010",
        "cache_ttl": "000100",
        "message_size": "001111",
        "context_size": "001111",
        "token_length": "101111",
    }[key]
    return _matches(
        text,
        tuple(
            (flag, delta, label == "1")
            for (flag, delta), label in zip(_INPUTS, table, strict=True)
        ),
    )
