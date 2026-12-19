"""R16. Reduced excerpts from be43f14. Model output never runs as code."""

import operator
import re
from itertools import product

# Integer inputs only, inclusive bounds. One definition drives prompt and solver.
_RANGES = {
    "context_range": (
        "adapters/base.py max_context_tokens (v1)",
        1,
        2048,
        (0, 1, 2048, 2049),
    ),
    "timeout_range": (
        "adapters/rwkv_process.py timeout_s",
        1,
        360,
        (0, 1, 360, 361, 60),
    ),
}
_OPS = (
    "Return only two space-separated operators. "
    "Choose _1_ from (and, or). _2_ is <, <=, ==, > or >=."
)
TASKS = {
    key: (
        f"Trace {source}. For each integer x in {values}, return 1 if "
        f"{low} <= x <= {high}, else 0. Return space-separated digits only."
    )
    for key, (source, low, high, values) in _RANGES.items()
}
TASKS.update(
    step_flags=(
        "Trace adapters/hf_worker.py. H denotes huginn-0125 and X another model.\n"
        "if steps not in {8, 16, 32, 64}: raise RuntimeError()\n"
        "if model != 'H' and steps != 8: raise RuntimeError()\n"
        "Cases (model, steps): (X,8), (X,16), (H,32), (H,12), (X,64), (H,64). "
        "Return only six space-separated digits, 1 if accepted and 0 if rejected."
    ),
    wheel_guard=(
        "Restore adapters/component.py. Reject archives exceeding either "
        "1024 entries or 8 MiB uncompressed. Both limits are inclusive.\n"
        "if entries > 1024 _1_ total_bytes _2_ 8 * 1024**2: raise RuntimeError()\n"
        + _OPS
    ),
    cancel_guard=(
        "Restore adapters/hf_worker.py. Stop immediately on cancellation "
        "or when the clock reaches or passes the deadline.\n"
        "if cancel.is_set() _1_ time.monotonic() _2_ deadline: break\n" + _OPS
    ),
)
STAGES = {key: ("C" if key.endswith("_guard") else "B") for key in TASKS}
_LOGIC = {"and": operator.and_, "or": operator.or_}
_COMPARE = {
    "<": operator.lt,
    "<=": operator.le,
    "==": operator.eq,
    ">": operator.gt,
    ">=": operator.ge,
}


def solve(key: str) -> str | None:
    if key not in _RANGES:
        return None
    _, low, high, values = _RANGES[key]
    return " ".join(str(int(low <= x <= high)) for x in values)


def _guard(text: str, flag: bool, delta: int) -> bool | None:
    logic, _, comparison = text.partition(" ")
    if logic not in _LOGIC or comparison not in _COMPARE:
        return None
    return _LOGIC[logic](flag, _COMPARE[comparison](delta, 0))


def _step_flags(answer: str) -> str | None:
    if re.fullmatch("[01]{6}", answer):
        answer = " ".join(answer)
    if not re.fullmatch(r"[01](?:[ \t]+[01]){5}", answer):
        return None
    bits = answer.split()
    # Check both model classes and a disallowed step, hold out H32 and X64.
    return (
        " ".join(bits)
        if bits[:2] == ["1", "0"] and bits[3] == "0" and bits[5] == "1"
        else None
    )


def validate(key: str, text: str) -> str | None:
    """Check only the declared probes. Unchecked bits are never inferred."""
    if len(text) > 128:
        return None
    answer = text.strip()
    if key in _RANGES:
        return answer if answer == solve(key) else None
    if key == "step_flags":
        return _step_flags(answer)
    if key not in ("wheel_guard", "cancel_guard"):
        return None
    answer = " ".join(answer.split())
    # No cancellation or entry overflow here. The other branch is held out.
    for delta, expected in ((-1, False), (0, key == "cancel_guard"), (1, True)):
        if _guard(answer, False, delta) is not expected:
            return None
    return answer


def passed(key: str, text: str) -> bool:
    """Strict independent grade, including the first branch and combined triggers."""
    if key in ("wheel_guard", "cancel_guard"):
        threshold = 8 * 1024**2 if key == "wheel_guard" else 60
        for flag, delta in product((False, True), (-4, -1, 0, 1, 17)):
            value = threshold + delta
            expected = flag or (
                value > threshold if key == "wheel_guard" else value >= threshold
            )
            if _guard(text, flag, delta) is not expected:
                return False
        return True
    return (
        text
        == {
            "context_range": "0 1 1 0",
            "timeout_range": "0 1 1 0 1",
            "step_flags": "1 0 1 0 0 1",
        }[key]
    )
