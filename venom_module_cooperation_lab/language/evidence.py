"""W1 evidence schema. Bump the relevant revision before changing semantics."""

import re


def versions() -> dict[str, str]:
    return {
        "instructions": "sal-w1-prompt-v1",
        "scorer": "sal-w1-strict-v1",
        "result": "sal-w1-result-v1",
    }


def decision(text: str) -> str:
    # Only an explicit answer at the beginning of the decision section counts.
    match = re.search(
        r"(?im)^[ \t]*+\**+(?:1[.)][ \t]*+)?(?:decyzja[:.][* \t]*+)?\**+(TAK|NIE)\b",
        text,
    )
    if not match or match.start() >= 100:
        return "unknown"
    answer = match[1].lower()
    if answer == "nie" and re.match(
        r"(?i)[* \t]++(?:wiem|mam\s+pewności|jestem\s+pew(?:ien|na|ny|ne))\b",
        text[match.end() :],
    ):
        return "unknown"
    return answer
