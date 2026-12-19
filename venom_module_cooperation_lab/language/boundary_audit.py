"""R21. Read-only replay of reduced guards, never execute a model answer."""

from collections.abc import Callable

from . import (
    coding_tasks,
    direct_tasks,
    pool_tasks,
    probe_tasks,
    routing_tasks,
    search_tasks,
)
from .store import State

VERSIONS = (
    "r14-python-v1",
    "r15-routing-v1",
    "r16-direct-v1",
    "r17-search-v1",
    "r18-probe-v1",
    "r19-pool-v1",
    "r20-order-v1",
)
KEYS = (
    ("stream_stop",),
    ("solver_limit",),
    ("wheel_guard", "cancel_guard"),
    tuple(search_tasks.EXAMPLES),
    tuple(probe_tasks.TASKS),
    tuple(pool_tasks.TASKS),
    ("model_name", "judge_score"),
)
GRADES = (
    coding_tasks.passed,
    routing_tasks.passed,
    direct_tasks.passed,
    search_tasks.passed,
    probe_tasks.passed,
    pool_tasks.passed,
)
INPUTS = probe_tasks._INPUTS
Probe = search_tasks.Probe
_FIXED_SEEDS: dict[str, tuple[Probe, ...]] = {
    "solver_limit": (
        (True, -1, False),
        (True, 0, True),
        (True, 1, True),
        (False, 0, False),
    ),
    "stream_stop": ((True, 0, True),),
}


def _observe(key: str, flag: bool, delta: int) -> Probe:
    if key in pool_tasks.TASKS:
        return pool_tasks._observe(key, flag, delta)
    if key in probe_tasks.TASKS:
        return probe_tasks._observe(key, flag, delta)
    # R14–17 specifications, expressed over the reduced predicate domain.
    label = {
        "stream_stop": flag and 7 + delta >= 7,
        "solver_limit": flag and 8 + delta >= 8,
        "wheel_guard": flag or 8388608 + delta > 8388608,
        "cancel_guard": flag or 60 + delta >= 60,
        "better": flag or 8 + delta < 8,
        "suite": flag or 384 + delta > 384,
        "expired": flag and 10 + delta >= 10,
        "prefix": flag and 3 + delta > 3,
    }[key]
    return flag, delta, label


def _seed(key: str, row: State) -> tuple[Probe, ...]:
    if key in pool_tasks.TASKS:
        source = row["policies"][-1]
        trace = pool_tasks.trace(key)
    elif key in probe_tasks.TASKS:
        source = row["comparison"][-1]["trace"]
        trace = probe_tasks.trace(key, 2)
    elif key in search_tasks.EXAMPLES:
        if row["search"] != search_tasks.trace(key):
            raise ValueError("search_trace")
        return search_tasks.EXAMPLES[key].initial
    elif key in _FIXED_SEEDS:
        return _FIXED_SEEDS[key]
    else:
        return tuple(
            (False, d, d > 0 or (d == 0 and key == "cancel_guard")) for d in (-1, 0, 1)
        )
    if any(source[k] != trace[k] for k in ("seed", "probes", "candidates")):
        raise ValueError("probe_trace")
    if key in pool_tasks.TASKS and source["expanded"] != trace["expanded"]:
        raise ValueError("expansion_changed")
    return tuple((f, d, y) for f, d, y in source["seed"])


def _pick(
    left: tuple[str, ...], available: list[tuple[bool, int]], adaptive: bool
) -> tuple[bool, int]:
    if not adaptive:
        return available[0]
    return max(available, key=lambda point: pool_tasks._gain(left, point))


def replay(
    seed: tuple[Probe, ...],
    observe: Callable[[bool, int], Probe],
    adaptive: bool,
    limit: int,
    options: tuple[str, ...],
) -> State:
    left = tuple(c for c in options if probe_tasks._matches(c, seed))
    available = [p for p in INPUTS if all(p != r[:2] for r in seed)]
    probes: list[Probe] = []
    while len(left) > 1 and available and len(probes) < limit:
        point = _pick(left, available, adaptive)
        available.remove(point)
        probe = observe(*point)
        probes.append(probe)
        left = tuple(c for c in left if probe_tasks._matches(c, (probe,)))
    return {
        "answer": left[0] if len(left) == 1 else None,
        "remaining": len(left),
        "probes": probes,
    }


def _previous(index: int, row: State) -> list[Probe]:
    previous: list[Probe] = []
    if index == 3 and row["search"]["probe"]:
        previous = [row["search"]["probe"]]
    elif index == 4:
        previous = row["comparison"][-1]["trace"]["probes"]
    elif index == 5:
        previous = row["policies"][-1]["probes"]
    return previous


def _archived(index: int, row: State, options: tuple[str, ...]) -> tuple[str, ...]:
    archived = options
    if index == 4:
        archived = search_tasks.CANDIDATES
    if index == 5 and not row["policies"][-1]["expanded"]:
        archived = search_tasks.CANDIDATES
    return archived


def _case(index: int, key: str, row: State) -> State:
    seed = _seed(key, row)
    options = pool_tasks.FULL if index >= 4 else search_tasks.CANDIDATES

    def observe(flag: bool, delta: int) -> Probe:
        return _observe(key, flag, delta)

    previous = _previous(index, row)
    prior = seed + tuple((f, d, y) for f, d, y in previous)
    arms = []
    archived = _archived(index, row, options)
    for strategy, limit in [
        ("fixed", 0),
        *((name, n) for n in range(1, 5) for name in ("fixed", "adaptive")),
        *((name, n) for name in ("archive", "full") for n in (0, 1)),
    ]:
        continuation = strategy in ("archive", "full")
        original_pool = strategy == "archive"
        adaptive = strategy != "fixed"
        run = replay(
            prior if continuation else seed,
            observe,
            adaptive,
            limit,
            archived if original_pool else options,
        )
        answer = run["answer"]
        arms.append(
            dict(
                continuation=continuation,
                adaptive=adaptive,
                original_pool=original_pool,
                limit=limit,
                **run,
                passed=None if answer is None else GRADES[index](key, answer),
            )
        )
    if index == 5:
        checked = row["policies"][-1]
        historical = checked["passed"]
        if historical is None:
            historical = next(
                a["passed"] for a in row["answers"] if a["format"] == "id"
            )
    elif index == 4:
        historical = row["comparison"][-1]["passed"]
    else:
        historical = row["passed"]
    if type(historical) is not bool:
        raise ValueError("missing_score")
    return {
        "task": key,
        "stage": index + 14,
        "seed": seed,
        "previous": previous,
        "historical": historical,
        "arms": arms,
    }


def _reports(history: list[State]) -> list[State]:
    # History is newest first. Anchor the cohort to the R20 source model.
    anchor = next(r for r in history if r.get("version") == VERSIONS[-1])
    baseline = anchor["baseline"]
    reports = [
        next(
            r
            for r in history
            if r.get("version") == v
            and r["local"] == anchor["local"]
            and (
                i != 5
                or (
                    r["source"] == baseline["source"]
                    and r["approval"] == baseline["approval"]
                )
            )
        )
        for i, v in enumerate(VERSIONS)
    ]
    for keys, report in zip(KEYS, reports, strict=True):
        names = [r["task"] for r in report["rows"]]
        if len(set(names)) != len(names) or not set(keys) <= set(names):
            raise ValueError("missing_tasks")
    return reports


def _summary(rows: list[State], n: int) -> State:
    items = [r["arms"][n] for r in rows]
    return {
        "continuation": items[0]["continuation"],
        "limit": items[0]["limit"],
        "original_pool": items[0]["original_pool"],
        "adaptive": items[0]["adaptive"],
        "correct": sum(a["passed"] is True for a in items),
        "wrong": sum(a["passed"] is False for a in items),
        "unresolved": sum(a["passed"] is None for a in items),
        "probes": sum(len(a["probes"]) for a in items),
    }


def audit(history: list[State]) -> State:
    try:
        reports = _reports(history)
        rows = [
            _case(i, r["task"], r)
            for i, report in enumerate(reports[:-1])
            for r in report["rows"]
            if r["task"] in KEYS[i]
        ]
        for r in reports[-1]["rows"]:
            original = next(a for a in r["answers"] if a["variant"] == "original")
            if original["passed"] is not next(
                x["historical"] for x in rows if x["task"] == r["task"]
            ):
                raise ValueError("baseline_changed")
        sources = [
            {k: r[k] for k in ("source", "version", "approval", "local_digest")}
            for r in reports
        ]
        return {
            "version": "r21-boundary-v1",
            "local_name": reports[-1]["local_name"],
            "sources": sources,
            "rows": rows,
            "historical": sum(r["historical"] for r in rows),
            "arms": [_summary(rows, i) for i in range(len(rows[0]["arms"]))],
        }
    except (StopIteration, KeyError, ValueError, TypeError, IndexError):
        return {}
