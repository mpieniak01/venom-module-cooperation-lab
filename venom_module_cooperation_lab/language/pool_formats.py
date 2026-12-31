"""R19. Matched local prompts and independent scores for candidate policies."""

from typing import TypedDict

from . import pool_tasks
from .store import State

POLICIES = ("base", "empty", "checked")
FORMATS = ("ops", "id")
CODES = dict(zip("ABCDEFGHIJKL", pool_tasks.FULL, strict=True))
_IDS = {pair: code for code, pair in CODES.items()}
_MENU = "; ".join(f"{code}: {pair}" for code, pair in CODES.items())
_OUTPUT = {
    "ops": "Return only the two operators separated by one space.",
    "id": "Return only the single uppercase letter identifying the pair.",
}


def _prompts() -> dict[str, str]:
    tasks = {}
    reverse = False
    for key, prompt in pool_tasks.TASKS.items():
        prompt = prompt.replace(" A ", " [logic] ").replace(" B ", " [comparison] ")
        for fmt in FORMATS[::-1] if reverse else FORMATS:
            tasks[f"{key}_{fmt}"] = (
                f"{prompt} Choose the two missing operators in order from this list: "
                f"{_MENU}. {_OUTPUT[fmt]}"
            )
        if pool_tasks.solve(key) is None:
            reverse = not reverse
    return tasks


TASKS = _prompts()
STAGES = dict.fromkeys(TASKS, "C")


def solve(key: str) -> str | None:
    task, fmt = key.rsplit("_", 1)
    pair = pool_tasks.solve(task)
    return _IDS[pair] if pair and fmt == "id" else pair


def decode(fmt: str, text: str) -> str | None:
    if len(text) > 128:
        return None
    if fmt == "id":
        return CODES.get(text.strip())
    pair = " ".join(text.split())
    return pair if pair in _IDS else None


def validate(key: str, text: str) -> str | None:
    task, fmt = key.rsplit("_", 1)
    pair = decode(fmt, text)
    if pair is None or pool_tasks.validate(task, pair) is None:
        return None
    return _IDS[pair] if fmt == "id" else pair


def passed(key: str, text: str) -> bool:
    task, fmt = key.rsplit("_", 1)
    pair = decode(fmt, text)
    return pair is not None and pool_tasks.passed(task, pair)


def qualification() -> State:
    return {
        "codes": CODES,
        "policies": {
            key: [
                {
                    "policy": p,
                    "trace": pool_tasks.trace(key, p),
                    "solution": pool_tasks.solve(key, p),
                }
                for p in POLICIES
            ]
            for key in pool_tasks.TASKS
        },
    }


def _answer(key: str, fmt: str, receipt: State) -> State:
    task = f"{key}_{fmt}"
    text = receipt["text"]
    accepted = validate(task, text) is not None
    return {
        "format": fmt,
        "valid": decode(fmt, text) is not None,
        "accepted": accepted,
        "passed": accepted and passed(task, text),
        "seconds": receipt["seconds"],
        "input_tokens": receipt["input_tokens"],
        "output_tokens": receipt["output_tokens"],
    }


def _policy(key: str, item: State) -> State:
    candidate = item["solution"]
    return dict(
        policy=item["policy"],
        **item["trace"],
        passed=None if candidate is None else pool_tasks.passed(key, candidate),
    )


class _PoolScore(TypedDict):
    policy: str
    solved: int
    correct: int
    wrong: int
    expanded: int


def metrics(receipts: State) -> State:
    rows = []
    for key, items in qualification()["policies"].items():
        policies = [_policy(key, item) for item in items]
        answers = (
            []
            if policies[-1]["passed"] is not None
            else [_answer(key, fmt, receipts[f"{key}_{fmt}"]) for fmt in FORMATS]
        )
        rows.append({"task": key, "policies": policies, "answers": answers})
    pools: list[_PoolScore] = []
    for i, policy in enumerate(POLICIES):
        decisions = [row["policies"][i] for row in rows]
        pools.append(
            {
                "policy": policy,
                "solved": sum(d["passed"] is not None for d in decisions),
                "correct": sum(d["passed"] is True for d in decisions),
                "wrong": sum(d["passed"] is False for d in decisions),
                "expanded": sum(d["expanded"] for d in decisions),
            }
        )
    formats = []
    for fmt in FORMATS:
        results = [a for row in rows for a in row["answers"] if a["format"] == fmt]
        totals = {
            field: sum(r[field] for r in results)
            for field in (
                "valid",
                "accepted",
                "passed",
                "input_tokens",
                "output_tokens",
            )
        }
        formats.append(
            dict(
                format=fmt,
                calls=len(results),
                **totals,
                final=pools[-1]["correct"] + totals["passed"],
            )
        )
    return {
        "rows": rows,
        "pools": pools,
        "formats": formats,
        "algorithm": pools[-1]["solved"],
        "local_calls": len(receipts),
        "codes": CODES,
    }
