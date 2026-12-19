"""R14: reduced public excerpts of venom_module_cooperation_lab at be43f14.

Only fixed Python operators run. No submitted program is compiled or executed.
"""

import itertools
import math
import operator
import re

_FIELDS = """repetitions: int = Field(default=1, ge=1, le=10)
decision_timeout_s: int = Field(default=30, ge=1, le=300)
max_context_tokens: int = Field(default=2048, ge=128, le=16384)"""
_FORMAT = "Reply only with the replacements in order, separated by a single space."
_READ = {
    "eval_defaults": (
        "decision_timeout_s.default max_context_tokens.default repetitions.default"
    ),
    "eval_bounds": "max_context_tokens.ge max_context_tokens.le decision_timeout_s.le",
}
TASKS = {
    key: "Extract these integer settings from evaluation/config.py: "
    f"{query}\n{_FIELDS}\n"
    "Return only the three integers in requested order separated by a single space."
    for key, query in _READ.items()
}
TASKS.update(
    poll_clamp=(
        "Restore the polling timeout in adapters/ollama.py backend_model_idle. "
        "Clamp remaining seconds to [0.1, 1.0], leaving interior values unchanged.\n"
        "timeout = _1_(0.1, _2_(1.0, remaining))\n"
        "Each hole is min or max. Example: remaining=0.4 gives 0.4. " + _FORMAT
    ),
    stream_stop=(
        "Restore SSE termination in api/routes.py. End the stream only when the run "
        "is terminal and all events through last_seq have been delivered. "
        "position is the last delivered sequence and can exceed last_seq.\n"
        "if terminal _1_ position _2_ last_seq: return\n"
        "_1_ is either `and` or `or`. _2_ is ==, >, >=, < or <=. "
        "Example: terminal=True, position=7, last_seq=7 must end. " + _FORMAT
    ),
)
_EXTREMA = {"min": min, "max": max}
_LOGIC = {"and": operator.and_, "or": operator.or_}
_COMPARE = {
    "==": operator.eq,
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
}


def _extract(key: str) -> str:
    fields = {}
    for line in _FIELDS.splitlines():
        name = line.partition(":")[0]
        for attr, value in re.findall(r"\b(\w+)=(\d+)", line):
            fields[f"{name}.{attr}"] = value
    return " ".join(fields[field] for field in _READ[key].split())


def _example(key: str, a: str, b: str) -> bool:
    if key == "poll_clamp":
        return (
            a in _EXTREMA
            and b in _EXTREMA
            and math.isclose(_EXTREMA[a](0.1, _EXTREMA[b](1.0, 0.4)), 0.4)
        )
    return (
        key == "stream_stop"
        and a in _LOGIC
        and b in _COMPARE
        and _LOGIC[a](True, _COMPARE[b](7, 7))
    )


def baseline(key: str) -> str:
    """Extract attributes or take the first enumerated patch passing the example."""
    if key in _READ:
        return _extract(key)
    choices = (_EXTREMA, _EXTREMA) if key == "poll_clamp" else (_LOGIC, _COMPARE)
    return next(
        f"{a} {b}" for a, b in itertools.product(*choices) if _example(key, a, b)
    )


def validate(key: str, text: str) -> str | None:
    """Only separators and inline Markdown may change. Never guess missing tokens."""
    if len(text) > 128:
        return None
    raw = text.strip()
    if raw.startswith("`") and raw.endswith("`"):
        raw = raw[1:-1].strip()
    parts = [token for group in raw.split(",") for token in (group.split() or [""])]
    normalized = " ".join(parts)
    if key in _READ:
        return normalized if normalized == _extract(key) else None
    return normalized if len(parts) == 2 and _example(key, *parts) else None


def passed(key: str, text: str) -> bool:
    """Independent strict oracle. Boundary cases are hidden from routing."""
    if key == "eval_defaults":
        return text == "30 2048 1"
    if key == "eval_bounds":
        return text == "128 16384 300"
    a, _, b = text.partition(" ")
    if key == "poll_clamp" and a in _EXTREMA and b in _EXTREMA:
        return all(
            _EXTREMA[a](0.1, _EXTREMA[b](1.0, x)) == expected
            for x, expected in [(-1, 0.1), (0.1, 0.1), (0.7, 0.7), (1, 1), (3, 1)]
        )
    if key == "stream_stop" and a in _LOGIC and b in _COMPARE:
        return all(
            _LOGIC[a](done, _COMPARE[b](position, 10)) == (done and position >= 10)
            for done, position in itertools.product([False, True], [9, 10, 11])
        )
    return False
