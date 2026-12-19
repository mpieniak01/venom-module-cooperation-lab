"""R19. Bounded guard search with independent expansion policies."""

from dataclasses import dataclass
from functools import partial

from .probe_tasks import _INPUTS, _matches
from .search_tasks import CANDIDATES, Probe, remaining

FULL = (*CANDIDATES, "and !=", "or !=")
TASKS = {
    "board_size": (
        "evaluation/games.py: for a list of empty cells, reject an invalid "
        "starting player or any board size other than nine. "
        "(player not in {'A','B'}) A len(board) B 9."
    ),
    "row_count": (
        "language/l2_formats.py: reject a tuple or list of rows if the "
        "container is not a list or its length differs from three. "
        "(not isinstance(rows, list)) A len(rows) B 3."
    ),
    "page_limit": (
        "storage.py: given an integer limit at most 100, reject a negative "
        "cursor or a limit below one. (after < 0) A limit B 1."
    ),
    "model_name": (
        "catalog.py: skip a model entry if its name is not a string or "
        "has more than 256 characters. (not isinstance(name, str)) A len(name) B 256."
    ),
    "judge_score": (
        "language/comparison_studies.py: count a valid judgment only if the "
        "turn matches the requested checkpoint and probability is strictly "
        "below 50. (turns == checkpoint) A probability B 50."
    ),
}
_SEEDS = {
    "board_size": ((False, -1), (False, 1)),
    "row_count": ((False, -1), (False, 0)),
    "page_limit": ((False, -1), (False, 1)),
    "model_name": ((True, 1),),
    "judge_score": ((False, 0),),
}


def _other(key: str, flag: bool, delta: int) -> bool:
    if key == "model_name":
        name = ["x"] * (256 + delta) if flag else "x" * (256 + delta)
        result = not isinstance(name, str) or len(name) > 256
    else:
        turns = "3" if flag else "1"
        result = turns == "3" and 50 + delta < 50
    return result


def _observe(key: str, flag: bool, delta: int) -> Probe:
    if key == "board_size":
        player = "X" if flag else "B"
        board = [""] * (9 + delta)
        result = player not in {"A", "B"} or len(board) != 9
    elif key == "row_count":
        items: list[dict[str, object]] = [{}] * (3 + delta)
        rows = tuple(items) if flag else items
        result = not isinstance(rows, list) or len(rows) != 3
    elif key == "page_limit":
        after, limit = (-1 if flag else 0), 1 + delta
        result = after < 0 or not 1 <= limit <= 100
    else:
        result = _other(key, flag, delta)
    return flag, delta, result


@dataclass(frozen=True)
class Search:
    seed: tuple[Probe, ...]
    initial: int
    probes: tuple[Probe, ...]
    left: tuple[str, ...]
    expansion: str | None


def _gain(left: tuple[str, ...], row: tuple[bool, int]) -> int:
    yes = sum(_matches(c, ((*row, True),)) for c in left)
    return min(yes, len(left) - yes)


def _expand(left: tuple[str, ...], policy: str) -> bool:
    return (not left and policy != "base") or (len(left) == 1 and policy == "checked")


def _search(key: str, policy: str) -> Search:
    if policy not in ("base", "empty", "checked"):
        raise ValueError("invalid_pool_policy")
    seed = tuple(_observe(key, *row) for row in _SEEDS[key])
    left = remaining(CANDIDATES, seed)
    initial = len(left)
    probes: tuple[Probe, ...] = ()
    expansion = None
    while True:
        # Even a singleton reached on the last probe must survive this check.
        if expansion is None and _expand(left, policy):
            expansion = "singleton" if left else "empty"
            left = tuple(c for c in FULL if _matches(c, seed + probes))
        if len(left) <= 1 or len(probes) == 2:
            break
        chosen = max(_INPUTS, key=partial(_gain, left))
        if not _gain(left, chosen):
            break
        probe = _observe(key, *chosen)
        probes += (probe,)
        left = tuple(c for c in left if _matches(c, (probe,)))
    return Search(seed, initial, probes, left, expansion)


def solve(key: str, policy: str = "checked") -> str | None:
    left = _search(key, policy).left
    return left[0] if len(left) == 1 else None


def trace(key: str, policy: str = "checked") -> dict[str, object]:
    result = _search(key, policy)
    count = len(result.left)
    return {
        "initial": result.initial,
        "remaining": count,
        "method": {0: "missing", 1: "unique"}.get(count, "ambiguous"),
        "expanded": result.expansion is not None,
        "expansion": result.expansion,
        "probes": [list(p) for p in result.probes],
        "seed": [list(p) for p in result.seed],
        "candidates": list(result.left),
    }


def validate(key: str, text: str) -> str | None:
    if len(text) > 128:
        return None
    answer = " ".join(text.split())
    result = _search(key, "checked")
    return (
        answer
        if answer in FULL and _matches(answer, result.seed + result.probes)
        else None
    )


def passed(key: str, text: str) -> bool:
    table = {
        "board_size": "101111",
        "row_count": "101111",
        "page_limit": "100111",
        "model_name": "001111",
        "judge_score": "000100",
    }[key]
    return text in FULL and _matches(
        text, tuple((f, d, y == "1") for (f, d), y in zip(_INPUTS, table, strict=True))
    )
