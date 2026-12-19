"""Independent W2 HEX probes. Decoders always receive canonical bytes."""

import re
from typing import Any

PROTOCOL = "sal-w2-hex-diagnostic-v1"
SCORER = "w2-hex-v1"
Record = dict[str, Any]
_PAIRS = (("A", "Ą"), ("Lodz", "Łódź"), ("07|Krakow", "07|Kraków"))


def schedule(model: str) -> list[dict[str, str]]:
    steps = []
    for i, pair in enumerate(_PAIRS, 1):
        for j, text in enumerate(pair):
            variant = "ascii" if text.isascii() else "utf8"
            encoded = text.encode("utf-8").hex()
            for offset in range(2):
                encode = (i + j + offset) % 2 == 1
                channel = "encode" if encode else "decode"
                case = f"hex{i}"
                steps.append(
                    {
                        "protocol": PROTOCOL,
                        "model": model,
                        "id": f"{case}-{variant}-{channel}",
                        "case": case,
                        "cluster": case,
                        "repeat": "1",
                        "variant": variant,
                        "channel": channel,
                        "role": "A" if encode else "B",
                        "source": "",
                        "payload": text if encode else encoded,
                        "key": encoded if encode else text,
                    }
                )
    return steps


def render(step: Record) -> str:
    instruction = (
        "Encode the text below as UTF-8 bytes. Output only contiguous hexadecimal "
        "digits, two per byte, without a prefix or spaces."
        if step["channel"] == "encode"
        else "Decode the hex bytes below as UTF-8. Output only the decoded text."
    )
    return (
        f"{instruction} Preserve case, accents, separators and leading zeros. "
        "No Markdown, quotes or explanation. Input ends at the final character."
        "\nInput:\n" + step["payload"]
    )


def score(step: Record, receipt: Record) -> Record:
    text = receipt["text"].strip()
    if step["channel"] == "encode":
        syntax = re.fullmatch(r"(?:[a-fA-F0-9]{2})+", text) is not None
        exact = syntax and text.lower() == step["key"]
    else:
        syntax = bool(text) and text.isprintable()
        exact = text == step["key"]
    issue = receipt.get("error")
    if not issue and not exact:
        issue = "incorrect" if syntax else "invalid_format"
    return {
        "checks": {"syntax": syntax, "schema": syntax, "exact": exact},
        "passed": not issue,
        "issue": issue,
    }


def _tokens(rows: list[Record]) -> int | None:
    values: list[Any] = [
        r.get(k) for r in rows for k in ("input_tokens", "output_tokens")
    ]
    return sum(values) if values and None not in values else None


def report(steps: list[Record], results: Record) -> Record:
    groups = []
    for variant in ("ascii", "utf8"):
        for channel in ("encode", "decode"):
            ids = [
                s["id"]
                for s in steps
                if s["variant"] == variant and s["channel"] == channel
            ]
            rows = [results[k] for k in ids if k in results]
            groups.append(
                {
                    "variant": variant,
                    "channel": channel,
                    "planned": len(ids),
                    "attempted": len(rows),
                    "passed": sum(r["original"]["passed"] for r in rows),
                    "scorable": sum(
                        not r.get("error") and r["original"]["checks"]["syntax"]
                        for r in rows
                    ),
                    "tokens": _tokens(rows),
                }
            )
    return {
        "hex_diagnostic": groups,
        "actual_tokens": _tokens(list(results.values())),
        "complete": len(results) == len(steps)
        and all(s["id"] in results for s in steps),
        "descriptive_only": True,
        "rows": [],
        "groups": [],
        "recognition": [],
    }
