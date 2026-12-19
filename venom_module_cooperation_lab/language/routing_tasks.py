"""R15. Reduced source excerpts from venom_module_cooperation_lab at be43f14.

Only fixed comparisons are executable. Never run text supplied by a model.
"""

import itertools
import operator
import re

_FIELDS = """max_turns: int = Field(default=8, ge=1, le=9)
reflection_max_new_tokens: int = Field(default=128, ge=32, le=256)"""
_PREFIX = "Read run_config.py. Return space-separated integers in this order: "
TASKS = {
    "turn_fields": _PREFIX + "max_turns.default max_turns.ge max_turns.le\n" + _FIELDS,
    "reflection_fields": _PREFIX
    + "reflection_max_new_tokens.ge reflection_max_new_tokens.le "
    + "reflection_max_new_tokens.default\n"
    + _FIELDS,
    "message_limit": (
        "Trace adapters/base.py with otherwise valid messages.\n"
        "limit = 512 if protocol == 'game-eval-v2' else 24\n"
        "if not messages or len(messages) > limit: raise LabError()\n"
        "Cases in order (protocol, count): ('other',24), ('other',25), "
        "('game-eval-v2',512), ('game-eval-v2',513). "
        "Return only four space-separated digits, 1 for accepted and 0 for rejected."
    ),
    "deadline": (
        "Trace remaining in adapters/base.py for finite seconds.\n"
        "value = deadline_s - now\n"
        "if value <= 0: raise LabError()\n"
        "return min(value, 120)\n"
        "now=100. For deadline_s in [100,101,220,221], return only four "
        "space-separated outputs in order. Use ERR for exceptions "
        "and integers otherwise."
    ),
    "solver_limit": (
        "Restore the state budget guard in evaluation/references.py. "
        "An improved path to an existing state never consumes a new slot. "
        "Reject insertion of a new state when the budget is full or exceeded.\n"
        "if child not in best _1_ len(best) _2_ max_states: raise LabError()\n"
        "_1_ is either `and` or `or`. _2_ is <, <=, >, >= or ==. "
        "Reply only with the two operators in order separated by a space."
    ),
}
STAGES = dict.fromkeys(TASKS, "B")
STAGES["solver_limit"] = "C"
_LOGIC = {"and": operator.and_, "or": operator.or_}
_COMPARE = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "==": operator.eq,
}


def solve(key: str) -> str | None:
    """Match a projection of literal integer Field declarations or abstain."""
    header, *lines = TASKS[key].splitlines()
    if not header.startswith(_PREFIX):
        return None
    attrs = {}
    for line in lines:
        match = re.fullmatch(
            r"(\w+): int = Field\(default=(\d+), ge=(\d+), le=(\d+)\)", line
        )
        if not match or match[1] in attrs:
            return None
        attrs[match[1]] = dict(
            zip(("default", "ge", "le"), match.groups()[1:], strict=True)
        )
    query = header.removeprefix(_PREFIX).split()
    if not query:
        return None
    try:
        return " ".join(
            attrs[field][name]
            for field, _, name in (part.partition(".") for part in query)
        )
    except KeyError:
        return None


def _patch(text: str, new: bool, size: int, limit: int) -> bool | None:
    logic, _, cmp = text.partition(" ")
    if logic not in _LOGIC or cmp not in _COMPARE:
        return None
    return _LOGIC[logic](new, _COMPARE[cmp](size, limit))


def _boundaries(key: str, answer: str) -> bool:
    if key == "solver_limit":
        return all(
            _patch(answer, new, size, 8) is expected
            for new, size, expected in (
                (True, 7, False),
                (True, 8, True),
                (True, 9, True),
                (False, 8, False),
            )
        )
    fields = answer.split()
    if key == "message_limit":
        return fields == [
            str(int(n <= limit))
            for n, limit in ((24, 24), (25, 24), (512, 512), (513, 512))
        ]
    if key == "deadline":
        return fields == [
            "ERR" if d <= 100 else str(min(d - 100, 120)) for d in (100, 101, 220, 221)
        ]
    return answer == solve(key)


def validate(key: str, text: str) -> str | None:
    if len(text) > 128:
        return None
    normalized = " ".join(
        token for group in text.split(",") for token in (group.split() or [""])
    )
    return normalized if _boundaries(key, normalized) else None


def passed(key: str, text: str) -> bool:
    """Strict final scoring, independent of solve and the routing probes."""
    if key == "solver_limit":
        return all(
            _patch(text, new, size, limit) is (new and size >= limit)
            for new, size, limit in itertools.product(
                (False, True), range(7), range(1, 6)
            )
        )
    return (
        text
        == {
            "turn_fields": "8 1 9",
            "reflection_fields": "32 256 128",
            "message_limit": "1 0 1 0",
            "deadline": "ERR 1 120 120",
        }[key]
    )


def replay_compact_flags(text: str) -> str | None:
    """Offline sensitivity check for message_limit only. Keep v1 frozen."""
    if not re.fullmatch("[01]{4}", text):
        return None
    return validate("message_limit", " ".join(text))
