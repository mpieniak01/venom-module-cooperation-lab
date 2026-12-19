"""R20. Change position or identifier independently, preserving the R19 instruction."""

from . import pool_formats, pool_tasks
from .store import State

CASES = ("model_name", "judge_score")
_codes = list(pool_formats.CODES)
MENUS = {
    "original": pool_formats.CODES,
    "position": dict(reversed(pool_formats.CODES.items())),
    "label": dict(
        zip(_codes[6:] + _codes[:6], pool_formats.CODES.values(), strict=True)
    ),
}


def _menu(variant: str) -> str:
    return "; ".join(f"{letter}: {pair}" for letter, pair in MENUS[variant].items())


def _prompt(task: str, variant: str) -> str:
    source = pool_formats.TASKS[task + "_id"]
    if source.count(_menu("original")) != 1:
        raise ValueError("invalid_pool_menu")
    return source.replace(_menu("original"), _menu(variant))


TASKS = {
    f"{task}_{variant}": _prompt(task, variant)
    for task, variants in zip(
        CASES, (("position", "label"), ("label", "position")), strict=True
    )
    for variant in variants
}
STAGES = dict.fromkeys(TASKS, "C")


def qualification() -> State:
    # Preserve order even when the archive sorts dictionary keys.
    return {
        "baseline": "r19-pool-v1",
        "menus": {v: [[k, p] for k, p in m.items()] for v, m in MENUS.items()},
        "controls": ["always_a", "always_first"],
        "cases": list(CASES),
    }


def solve(_key: str) -> None:
    return None


def _decode(variant: str, text: str) -> str | None:
    return MENUS[variant].get(text.strip()) if len(text) <= 128 else None


def validate(key: str, text: str) -> str | None:
    task, variant = key.rsplit("_", 1)
    pair = _decode(variant, text)
    return text.strip() if pair and pool_tasks.validate(task, pair) else None


def passed(key: str, text: str) -> bool:
    task, variant = key.rsplit("_", 1)
    pair = _decode(variant, text)
    return pair is not None and pool_tasks.passed(task, pair)


def _answer(task: str, variant: str, receipt: State) -> State:
    text = receipt["text"]
    key = f"{task}_{variant}"
    pair = _decode(variant, text)
    code = text.strip() if pair else None
    menu = MENUS[variant]
    return {
        "variant": variant,
        "code": code,
        "pair": pair,
        "position": list(menu).index(code) + 1 if code else None,
        "accepted": validate(key, text) is not None,
        "passed": passed(key, text),
        "always_a": pool_tasks.passed(task, menu["A"]),
        "always_first": pool_tasks.passed(task, next(iter(menu.values()))),
        "input_tokens": receipt["input_tokens"],
        "output_tokens": receipt["output_tokens"],
        "seconds": receipt["seconds"],
    }


def metrics(receipts: State, baseline: State) -> State:
    rows: list[State] = []
    for task in CASES:
        answers = [
            _answer(
                task, v, baseline[task] if v == "original" else receipts[f"{task}_{v}"]
            )
            for v in MENUS
        ]
        rows.append({"task": task, "answers": answers})
    conditions = []
    for i, variant in enumerate(MENUS):
        results = [row["answers"][i] for row in rows]
        conditions.append(
            {
                "variant": variant,
                "total": len(results),
                "valid": sum(a["code"] is not None for a in results),
                "passed": sum(a["passed"] for a in results),
                "first": sum(a["position"] == 1 for a in results),
                "letter_a": sum(a["code"] == "A" for a in results),
                "always_a": sum(a["always_a"] for a in results),
                "always_first": sum(a["always_first"] for a in results),
                "same_pair": sum(
                    a["pair"] is not None and a["pair"] == r["answers"][0]["pair"]
                    for a, r in zip(results, rows, strict=True)
                ),
            }
        )
    return {
        "rows": rows,
        "conditions": conditions,
        "local_calls": len(receipts),
        "reused": len(baseline),
        "menus": qualification()["menus"],
    }
