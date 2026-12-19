"""Descriptive pilot results. Never estimate missing tokenizer receipts."""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from collections.abc import Iterator
from typing import Any

from .cases import Case
from .evidence import decision
from .hybrid import PAIRED_FORMATS, delivered
from .references import REFERENCES, diagnostic, reference

Record = dict[str, Any]


def _total(values: list[int | None]) -> int | None:
    if None in values:
        return None
    return sum(value for value in values if value is not None)


def _cost(receipts: list[Record]) -> int | None:
    return _total(
        [
            receipt.get(field)
            for receipt in receipts
            for field in ("input_tokens", "output_tokens")
        ]
    )


def _reject_constant(_: str) -> None:
    raise ValueError("nonfinite_json")


def _json_valid(text: str) -> bool:
    try:
        # The default JSON decoder also accepts NaN and Infinity.
        json.loads(text, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return False
    return True


def _can_diagnose(receipt: Record, error: str | None) -> bool:
    if error is None:
        return True
    kinds = receipt.get("field_errors", (error,))
    return bool(kinds) and all(kind == "invalid_response_format" for kind in kinds)


def _assessment(case: Case, b1: Record, b2: Record, error: str | None) -> Record:
    interpretation = b1.get("text", "")
    patch = b2.get("text", "")
    read_error = b1.get("error") or (None if interpretation.strip() else "empty_read")
    patch_error = b2.get("error") or (None if patch.strip() else "empty_patch")
    read = (
        {}
        if error or not _can_diagnose(b1, read_error)
        else case.interpret(interpretation)
    )
    checks = {} if error or not _can_diagnose(b2, patch_error) else case.grade(patch)
    return {
        "interpretation": interpretation,
        "patch": patch,
        "read_values": bool(read) and diagnostic(case, interpretation, patch=False),
        "patch_values": bool(checks) and diagnostic(case, patch, patch=True),
        "interpret_checks": read,
        "patch_checks": checks,
        "understood": not read_error and bool(read) and all(read.values()),
        "passed": not patch_error and bool(checks) and all(checks.values()),
        "error": error or read_error or patch_error,
        "errors": {"A": error, "B1": read_error, "B2": patch_error},
    }


def _row(
    step: dict[str, str], results: dict[str, Record], b1: Record, b2: Record
) -> Record:
    if "comparison" in b2:
        return {**b2["comparison"], "interpretation": b1["text"], "patch": b2["text"]}
    case, fixed = reference(step["case"], step["variant"])
    variant = step["variant"]
    a = results[step["source"]] if step["source"] else {}
    message = delivered(a, variant) if step["source"] else fixed
    path = [a, b2] if step["source"] else [b2]
    error = a.get("error")
    if step["source"] and not message.strip():
        error = error or "empty_message"
    return {
        **{k: step[k] for k in ("case", "sender", "receiver", "variant", "source")},
        "message": message,
        **(
            {"map_exact": a.get("map_exact", False)}
            if variant in PAIRED_FORMATS
            else {}
        ),
        **_assessment(case, b1, b2, error),
        "json_valid": _json_valid(message)
        if variant.removesuffix("_flip")
        in (
            "json",
            "compact_json",
            "lib_json",
            "paired_map",
            "paired_json",
            "bench_map",
            "bench_json",
            "bench_map_3",
            "bench_map_9",
        )
        else None,
        "tokens": _cost(path),
        "sender_output_tokens": a.get("output_tokens"),
        "receiver_input_tokens": b2.get("input_tokens"),
        "seconds": _seconds(path),
    }


def _summary(rows: list[Record]) -> Record:
    tokens = _total([r["tokens"] for r in rows])
    passed = sum(r["passed"] for r in rows)
    times = sorted(r["seconds"] for r in rows if r["seconds"] is not None)
    return {
        **{k: rows[0][k] for k in ("sender", "receiver", "variant")},
        "count": len(rows),
        "passed": passed,
        "read_values": sum(r["read_values"] for r in rows),
        "patch_values": sum(r["patch_values"] for r in rows),
        "understood": sum(r["understood"] for r in rows),
        "errors": sum(bool(r["error"]) for r in rows),
        "tokens": tokens,
        "tokens_per_pass": tokens / passed if tokens is not None and passed else None,
        "p50_seconds": statistics.median(times) if times else None,
        "p95_seconds": times[math.ceil(0.95 * len(times)) - 1] if times else None,
    }


def _groups(rows: list[Record]) -> list[Record]:
    grouped: dict[tuple[str, str, str], list[Record]] = defaultdict(list)
    for row in rows:
        grouped[row["sender"], row["receiver"], row["variant"]].append(row)
    summaries = []
    for (sender, receiver, _), group in grouped.items():
        summary = _summary(group)
        for language in ("pl", "en"):
            base = grouped.get((sender, receiver, language), [])
            savings = None
            if {r["case"] for r in group} == {r["case"] for r in base} and not any(
                r["error"] for r in group + base
            ):
                denominator = _total([r["tokens"] for r in base])
                if denominator and summary["tokens"] is not None:
                    savings = 1 - summary["tokens"] / denominator
            summary[f"savings_vs_{language}"] = savings
        summaries.append(summary)
    return summaries


def _merge_fields(receipts: list[Record]) -> Record:
    # Each call must supply exactly one value. A blank field must never
    # shift subsequent values into a different slot.
    texts = [r.get("text", "").strip() for r in receipts]
    errors = {
        i: r.get("error") or "empty_field"
        for i, (r, text) in enumerate(zip(receipts, texts, strict=True), 1)
        if r.get("error") or not text
    }
    kinds = set(errors.values())
    if not all(texts):
        kinds.add("empty_field")
    return {
        "text": " ".join(texts),
        **(
            {"comparison": receipts[-1]["comparison"]}
            if "comparison" in receipts[-1]
            else {}
        ),
        "field_errors": kinds,
        "error": ", ".join(f"{i}:{kind}" for i, kind in errors.items()) or None,
        "input_tokens": _total([r.get("input_tokens") for r in receipts]),
        "output_tokens": _total([r.get("output_tokens") for r in receipts]),
        "seconds": _seconds(receipts),
    }


def _seconds(receipts: list[Record]) -> float | None:
    if any(r.get("seconds") is None for r in receipts):
        return None
    return sum(r["seconds"] for r in receipts)


def _receipts(
    steps: list[dict[str, str]], results: dict[str, Record]
) -> Iterator[tuple[dict[str, str], Record | None]]:
    fields: list[Record] = []
    for step in steps:
        result = results.get(step["id"])
        if "field" in step:
            if step["field"] == "1":
                fields = []
            if result is not None:
                fields.append(result)
            if step["last"] != "1":
                continue
            result = (
                _merge_fields(fields) if len(fields) == int(step["field"]) else None
            )
        yield step, result


def _missing_sender(source: str, results: dict[str, Record]) -> bool:
    return bool(source) and source not in results


def report(steps: list[dict[str, str]], results: dict[str, Record]) -> Record:
    """Only join complete triples. Actual spend includes B1 and unfinished rows."""
    rows: list[Record] = []
    recognition: list[Record] = []
    readers: dict[str, list[bool]] = defaultdict(list)
    expected: dict[str, int] = defaultdict(int)
    interpretations: dict[tuple[str, ...], Record] = {}
    for step, result in _receipts(steps, results):
        source = step["source"]
        if source and step["role"] == "B2":
            expected[source] += 1
        if result is None or _missing_sender(source, results):
            continue
        key = tuple(step[k] for k in ("case", "sender", "receiver", "variant"))
        if step["variant"] == "recognition":
            recognition.append({"model": step["model"], **result})
        elif step["role"] == "B1":
            interpretations[key] = result
        elif step["role"] == "B2" and key in interpretations:
            row = _row(step, results, interpretations[key], result)
            rows.append(row)
            if source:
                readers[source].append(row["understood"])
    complete = [values for k, values in readers.items() if len(values) == expected[k]]
    return {
        "rows": rows,
        "pairs": _pairs(rows),
        "groups": _groups(rows),
        "recognition": recognition,
        "actual_tokens": _cost(list(results.values())),
        "messages_evaluated": len(complete),
        "understood_by_all": sum(all(values) for values in complete),
    }


def _pairs(rows: list[Record]) -> list[Record]:
    index = {(r["receiver"], r["case"], r["variant"]): r for r in rows}
    pairs = []
    for (receiver, key, variant), original in index.items():
        alternate = index.get((receiver, key, variant + "_flip"))
        if variant in REFERENCES and alternate:
            pairs.append(
                {
                    "receiver": receiver,
                    "case": key,
                    "variant": variant,
                    **{
                        k: original[k] and alternate[k]
                        for k in ("understood", "passed", "read_values", "patch_values")
                    },
                }
            )
    return pairs


def response_issue(
    text: str, reason: str | None, tokens: int | None, limit: int, inputs: int | None
) -> str | None:
    """Check integrity independently of the expected answer."""
    if reason in ("length", "max_tokens", "max_output_tokens") or (
        type(tokens) is int and tokens >= limit
    ):
        return "token_limit"
    if reason not in (None, "stop", "end_turn"):
        return "incomplete_generation"
    if not text.strip():
        return "empty_response"
    if type(tokens) is not int or tokens <= 0 or type(inputs) is not int or inputs <= 0:
        return "missing_usage"
    return None


def local_issue(step: dict[str, str], result: Record, limit: int) -> str | None:
    issue = response_issue(
        result["raw_text"] if "raw_text" in result else result["text"],
        result["stop_reason"],
        result["output_tokens"],
        limit,
        result["input_tokens"],
    )
    if issue or result["error"]:
        return issue or str(result["error"])
    text = result["text"]
    if step["role"] == "A":
        if step["variant"] in ("json", "compact_json") and not _json_valid(text):
            return "invalid_json"
        return None
    case, _ = reference(step["case"], step["variant"])
    if "field" in step:
        criterion = case.criteria[int(step["field"]) - 1]
        allowed = (
            criterion.fragments
            if step["role"] == "B2"
            else criterion.concepts + "/unknown"
        )
        valid = text.strip() in allowed.split("/")
    else:
        grade = case.grade if step["role"] == "B2" else case.interpret
        valid = grade(text)["format"]
    return None if valid else "invalid_response_format"


def original_score(step: Record, result: Record) -> Record:
    """One receipt, even when STOP prevents completion of a pair."""
    issue = result["error"]
    text = result["text"]
    if step["role"] == "A":
        score = {"issue": issue, "passed": None}
        if step["variant"] == "recognition":
            score["answer"] = decision(text) if not issue else "unknown"
        return score
    case, _ = reference(step["case"], step["variant"])
    patch = step["role"] == "B2"
    if "field" in step:
        criterion = case.criteria[int(step["field"]) - 1]
        expected = criterion.solution if patch else criterion.meaning
        checks = {criterion.name: text.strip() == expected}
    else:
        checks = (case.grade if patch else case.interpret)(text)
    return {
        "issue": issue,
        "checks": checks,
        "passed": not issue and bool(checks) and all(checks.values()),
        "values": _can_diagnose(result, issue) and diagnostic(case, text, patch=patch),
    }


def freeze_receipt(state: Record, step: Record, result: Record) -> None:
    result["original"] = original_score(step, result)
    if step["role"] != "B2" or step.get("last", "1") != "1":
        return
    # The planner emits adjacent B1/B2 groups, including single-field calls.
    width = int(step.get("field", "1"))
    end = state["done"]
    pair = state["steps"][end - 2 * width : end]
    receipts = state["results"]
    b1, b2 = (item for _, item in _receipts(pair, receipts))
    if b1 is None or b2 is None:
        raise ValueError("incomplete_language_pair")
    row = _row(step, receipts, b1, b2)
    result["comparison"] = {
        k: v for k, v in row.items() if k not in ("interpretation", "patch")
    }
