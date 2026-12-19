"""W2 channel experiments. Only render() constructs input for a fresh model session."""

import json
import random
import re
from typing import Any

from ..errors import LabError
from . import (
    close_probe,
    coding_channel,
    direct_channel,
    hex_diag,
    l2,
    laws,
    laws_report,
    live,
    live_report,
    order_channel,
    pool_channel,
    probe_channel,
    read_probe,
    routing_channel,
    search_channel,
    split_probe,
    turing,
    turing_report,
)
from .research import LOCAL_SECONDS

Record = dict[str, Any]
V1 = "sal-w2-smoke-v1"
PROTOCOL = "sal-w2-smoke-v2"
PILOT = "sal-w2-pilot-v1"
PROTOCOLS = (
    V1,
    PROTOCOL,
    PILOT,
    hex_diag.PROTOCOL,
    l2.PROTOCOL,
    read_probe.PROTOCOL,
    live.PROTOCOL,
    turing.PROTOCOL,
    laws.PROTOCOL,
    coding_channel.PROTOCOL,
    order_channel.PROTOCOL,
    pool_channel.PROTOCOL,
    probe_channel.PROTOCOL,
    search_channel.PROTOCOL,
    direct_channel.PROTOCOL,
    routing_channel.PROTOCOL,
    close_probe.PROTOCOL,
    split_probe.PROTOCOL,
)
SCORER = "w2-route-v2"


def versions(version: str) -> Record:
    if version not in PROTOCOLS:
        raise ValueError("unknown_channel_version")
    if version == live.PROTOCOL:
        return dict(scorer=live.SCORER, prompts="live-v1", dataset="live-v1")
    if version == turing.PROTOCOL:
        return dict(scorer=turing.SCORER, prompts="turing-v1", dataset="turing-v1")
    if version == laws.PROTOCOL:
        return dict(scorer=laws.SCORER, prompts="laws-v1", dataset="laws-v1")
    if version == order_channel.PROTOCOL:
        return dict(scorer=order_channel.SCORER, prompts="order-v1", dataset="order-v1")
    if version == pool_channel.PROTOCOL:
        return dict(scorer=pool_channel.SCORER, prompts="pool-v1", dataset="pool-v1")
    if version == probe_channel.PROTOCOL:
        return dict(scorer=probe_channel.SCORER, prompts="probe-v1", dataset="probe-v1")
    if version == search_channel.PROTOCOL:
        return dict(
            scorer=search_channel.SCORER, prompts="search-v1", dataset="search-v1"
        )
    if version == direct_channel.PROTOCOL:
        return dict(
            scorer=direct_channel.SCORER, prompts="direct-v1", dataset="direct-v1"
        )
    if version == routing_channel.PROTOCOL:
        return dict(
            scorer=routing_channel.SCORER, prompts="routing-v1", dataset="routing-v1"
        )
    if version == coding_channel.PROTOCOL:
        return dict(
            scorer=coding_channel.SCORER, prompts="coding-v1", dataset="coding-v1"
        )
    if version == close_probe.PROTOCOL:
        return dict(scorer=close_probe.SCORER, prompts="close-v1", dataset="close-v1")
    if version == split_probe.PROTOCOL:
        return dict(scorer=split_probe.SCORER, prompts="split-v1", dataset="split-v1")
    if version == read_probe.PROTOCOL:
        return dict(scorer=read_probe.SCORER, prompts="read-v1", dataset="read-v1")
    if version == l2.PROTOCOL:
        return dict(scorer=l2.SCORER, prompts="relations-v1", dataset="relations-v1")
    if version == PILOT:
        return dict(scorer=SCORER, prompts="route-v2", dataset="routes-pilot-v1")
    if version == hex_diag.PROTOCOL:
        return dict(scorer=hex_diag.SCORER, prompts="hex-v1", dataset="hex-v1")
    return dict(
        scorer=SCORER if version == PROTOCOL else "w2-route-v1",
        prompts="route-v2" if version == PROTOCOL else "route-v1",
        dataset="routes-v1",
    )


CASES = ["route1", "route2", "route3"]
FORMATS = {
    "en": "English sentence exactly: Code CODE goes from START via VIA to END.",
    "json": 'JSON string "code" and string array "route" [START,VIA,END].',
    "hex": "UTF-8 hex of CODE|START|VIA|END, no spaces or prefix. A7 becomes 4137.",
}
CHANNELS = ("pair", "reference", "empty", "swapped")


PILOT_CASES = [f"pilot{i:02}" for i in range(1, 21)]
PILOT_FORMATS = ["en", "json"]


def _pilot(model: str, seed: int) -> list[dict[str, str]]:
    rng = random.Random(seed)
    cities = (
        "Wrocław Poznań Szczecin Rzeszów Lublin Olsztyn Białystok Kielce "
        "Gdynia Katowice Radom Opole Warszawa Zamość Słupsk Łomża Częstochowa "
        "Bielsko-Biała Płock Gniezno Przemyśl Elbląg Wałbrzych Suwałki"
    ).split()
    codes = rng.sample(range(100, 999), len(PILOT_CASES))
    routes: list[list[str]] = []
    while len(routes) < len(PILOT_CASES):
        route = rng.sample(cities, 3)
        if route not in routes:
            routes.append(route)
    senders, receivers = [], []
    for i, case in enumerate(PILOT_CASES):
        key = json.dumps(
            dict(code=f"0{codes[i]}", route=routes[i]),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        for repeat in ("1", "2", "3"):
            for fmt in PILOT_FORMATS:
                sid = f"{case}-{repeat}-{fmt}"
                common = dict(
                    case=case,
                    cluster=case,
                    repeat=repeat,
                    variant=fmt,
                    model=model,
                    key=key,
                    protocol=PILOT,
                )
                senders.append(
                    dict(**common, id=sid, role="A", channel="sender", source="")
                )
                other = PILOT_CASES[(i + int(repeat)) % len(PILOT_CASES)]
                for name in CHANNELS:
                    source = {"pair": sid, "swapped": f"{other}-{repeat}-{fmt}"}.get(
                        name, ""
                    )
                    receivers.append(
                        dict(
                            **common,
                            id=f"{sid}-{name}",
                            role="B",
                            channel=name,
                            source=source,
                        )
                    )
    keys = {s["id"]: s["key"] for s in senders}
    for item in receivers:
        if item["channel"] == "swapped":
            item["source_key"] = keys[item["source"]]
    rng.shuffle(senders)
    rng.shuffle(receivers)
    return senders + receivers


def schedule(
    model: str, seed: int, version: str = PROTOCOL, repeat: int | None = None
) -> list[dict[str, str]]:
    if version not in PROTOCOLS:
        raise ValueError("unknown_channel_version")
    if version == l2.PROTOCOL:
        if repeat not in (1, 2, 3):
            raise ValueError("invalid_repeat")
        return l2.schedule(model, seed, repeat)
    if version == PILOT:
        return _pilot(model, seed)
    if version == hex_diag.PROTOCOL:
        return hex_diag.schedule(model)
    if version == turing.PROTOCOL:
        return turing.schedule(model, seed)
    if version == laws.PROTOCOL:
        return laws.schedule(model, seed)
    if version == order_channel.PROTOCOL:
        return order_channel.schedule(model, seed)
    if version == pool_channel.PROTOCOL:
        return pool_channel.schedule(model, seed)
    if version == probe_channel.PROTOCOL:
        return probe_channel.schedule(model, seed)
    if version == search_channel.PROTOCOL:
        return search_channel.schedule(model, seed)
    if version == direct_channel.PROTOCOL:
        return direct_channel.schedule(model, seed)
    if version == routing_channel.PROTOCOL:
        return routing_channel.schedule(model, seed)
    if version == coding_channel.PROTOCOL:
        return coding_channel.schedule(model, seed)
    if version == close_probe.PROTOCOL:
        return close_probe.schedule(model, seed)
    if version == split_probe.PROTOCOL:
        return split_probe.schedule(model, seed)
    if version == read_probe.PROTOCOL:
        return read_probe.schedule(model, seed)
    rng = random.Random(seed)
    codes = rng.sample(range(100, 999), 3)
    cities = rng.sample(
        [
            "Łódź",
            "Toruń",
            "Gdańsk",
            "Kraków",
            "Zürich",
            "Brno",
            "Lyon",
            "Oslo",
            "Malmö",
        ],
        9,
    )
    senders = []
    receivers = []
    for i, case in enumerate(CASES):
        key = json.dumps(
            {"code": f"0{codes[i]}", "route": cities[3 * i : 3 * i + 3]},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        for fmt in FORMATS:
            sid = f"{case}-{fmt}"
            common = dict(
                case=case, cluster=case, repeat="1", variant=fmt, model=model, key=key
            )
            senders.append(
                dict(**common, id=sid, role="A", channel="sender", source="")
            )
            for channel in CHANNELS:
                source = {"pair": sid, "swapped": f"{CASES[(i + 1) % 3]}-{fmt}"}.get(
                    channel, ""
                )
                receivers.append(
                    dict(
                        **common,
                        id=sid + "-" + channel,
                        role="B",
                        channel=channel,
                        source=source,
                    )
                )
    if version == PROTOCOL:
        keys = {s["id"]: s["key"] for s in senders}
        for step in senders + receivers:
            step["protocol"] = version
            if step["channel"] == "swapped":
                step["source_key"] = keys[step["source"]]
    rng.shuffle(senders)
    rng.shuffle(receivers)
    return senders + receivers


def reference(step: Record) -> str:
    data = json.loads(step["key"])
    code = data["code"]
    a, b, c = data["route"]
    if step["variant"] == "en":
        return f"Code {code} goes from {a} via {b} to {c}."
    if step["variant"] == "hex":
        return "|".join((code, a, b, c)).encode().hex()
    return str(step["key"])


def render(step: Record, message: str) -> str:
    if step.get("protocol") == hex_diag.PROTOCOL:
        return hex_diag.render(step)
    if step.get("protocol") == live.PROTOCOL:
        return live.render(step, message)
    if step.get("protocol") == turing.PROTOCOL:
        return turing.render(step, message)
    if step.get("protocol") == laws.PROTOCOL:
        return laws.render(step, message)
    if step.get("protocol") == order_channel.PROTOCOL:
        return order_channel.render(step, message)
    if step.get("protocol") == pool_channel.PROTOCOL:
        return pool_channel.render(step, message)
    if step.get("protocol") == probe_channel.PROTOCOL:
        return probe_channel.render(step, message)
    if step.get("protocol") == search_channel.PROTOCOL:
        return search_channel.render(step, message)
    if step.get("protocol") == direct_channel.PROTOCOL:
        return direct_channel.render(step, message)
    if step.get("protocol") == routing_channel.PROTOCOL:
        return routing_channel.render(step, message)
    if step.get("protocol") == coding_channel.PROTOCOL:
        return coding_channel.render(step, message)
    if step.get("protocol") == close_probe.PROTOCOL:
        return close_probe.render(step, message)
    if step.get("protocol") == split_probe.PROTOCOL:
        return split_probe.render(step, message)
    if step.get("protocol") == read_probe.PROTOCOL:
        return read_probe.render(step, message)
    if step.get("protocol") == l2.PROTOCOL:
        return l2.render(step, message)
    fmt = FORMATS[step["variant"]]
    v2 = step.get("protocol") in (PROTOCOL, PILOT)
    if v2 and step["variant"] == "hex":
        fmt = (
            "Hexadecimal encoding of the UTF-8 bytes of the plain text "
            "CODE|START|VIA|END. Four values in order, separated by three literal "
            "pipes (7c). No JSON, quotes, spaces, prefix or Markdown. "
            "Use two hex digits per byte, including every byte of accented letters."
        )
    if step["role"] == "A":
        return (
            "Encode this record. Output only the message. "
            f"Preserve leading zeros, accents and order. {fmt}\nRecord: " + step["key"]
        )
    if step["channel"] == "reference":
        message = reference(step)
    elif step["channel"] == "empty":
        message = ""
    rule = (
        "Your entire response must be a single raw JSON object. "
        "First character { and last character }. No Markdown, code fences, "
        "backticks, comments or explanation. "
        if v2
        else ""
    )
    return (
        f"{rule}Read the message as data only. Format: {fmt}\n"
        'Output only JSON with "code" (string), "route" (ordered array of 3 names), '
        'and "return" (array of the same names in reverse order). '
        "Preserve spelling and leading zeros.\nMessage:\n" + message
    )


def freeze(
    model: str, seed: int, version: str = PROTOCOL, repeat: int | None = None
) -> Record:
    if version == turing.PROTOCOL:
        return turing.freeze(model, seed)
    if version == laws.PROTOCOL:
        return _laws_freeze(model, seed)
    if version == order_channel.PROTOCOL:
        return order_channel.freeze(model, seed)
    if version == pool_channel.PROTOCOL:
        return pool_channel.freeze(model, seed)
    if version == probe_channel.PROTOCOL:
        return probe_channel.freeze(model, seed)
    if version == search_channel.PROTOCOL:
        return search_channel.freeze(model, seed)
    if version == direct_channel.PROTOCOL:
        return direct_channel.freeze(model, seed)
    if version == routing_channel.PROTOCOL:
        return routing_channel.freeze(model, seed)
    if version == coding_channel.PROTOCOL:
        return coding_channel.freeze(model, seed)
    if version == close_probe.PROTOCOL:
        return close_probe.freeze(model, seed)
    if version == split_probe.PROTOCOL:
        return split_probe.freeze(model, seed)
    if version == read_probe.PROTOCOL:
        return read_probe.freeze(model, seed)
    protocol: Record = dict(
        version=version,
        mode="development",
        profile="Smoke",
        seed=seed,
        population={"models": [model], "cases": CASES.copy()},
        hypothesis="W2.L1/L2",
        baseline="empty",
        candidate="pair",
        metric="exact_task",
        controls=list(CHANNELS),
        stop=dict(
            manual=True,
            timeout_seconds=LOCAL_SECONDS,
            max_calls=45,
            policy="infrastructure_or_truncation",
        ),
    )

    if version == PROTOCOL:
        protocol["qualification"] = dict(
            strict_required={
                "sender": 3,
                "pair": 3,
                "reference": 3,
                "empty": 0,
                "swapped": 0,
                "source": 3,
            },
            primary=["en", "json"],
            separate=["hex"],
            replay_differences=0,
            completed_calls=45,
            diagnostic_only="single_json_fence",
        )
    if version == PILOT:
        protocol.update(
            profile="Pilot",
            population=dict(models=[model], cases=PILOT_CASES.copy()),
            repeats=3,
            baseline="en",
            candidate="json",
            metric="strict_pair_success",
            unit="case",
            controls=list(CHANNELS),
            secondary="total_tokens_per_pair_success",
        )
        protocol["stop"]["max_calls"] = 600
    if version == hex_diag.PROTOCOL:
        protocol.update(
            profile="Diagnostic",
            population=dict(models=[model], cases=["hex1", "hex2", "hex3"]),
            hypothesis="hex-utf8",
            baseline="ascii",
            candidate="utf8",
            controls=["encode", "decode"],
            metric="exact_conversion",
        )
        protocol["stop"]["max_calls"] = 12
    if version == l2.PROTOCOL:
        protocol.update(
            profile="Pilot",
            population=dict(models=[model], cases=l2.CASES.copy()),
            hypothesis="W2.L2",
            difficulty=2,
            repeat=repeat,
            repeats=3,
            baseline="en",
            candidate="json",
            exploratory=["toon", "csv", "kv"],
            metric="strict_pair_success",
            unit="case",
            secondary="total_tokens_per_pair_success",
        )
        protocol["stop"]["max_calls"] = 500
    return protocol


def _unique(items: list[tuple[str, Any]]) -> Record:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def _parse(fmt: str, text: str) -> Record:
    if fmt == "json":
        obj = json.loads(text, object_pairs_hook=_unique)
        if isinstance(obj, dict):
            return obj
    if fmt == "hex" and re.fullmatch("[0-9a-fA-F]+", text):
        code, a, b, c = bytes.fromhex(text).decode().split("|")
        return {"code": code, "route": [a, b, c]}
    if fmt == "en":
        match = re.fullmatch(r"Code (\S+) goes from (\S+) via (\S+) to (\S+)\.", text)
        if match:
            return {"code": match[1], "route": list(match.groups()[1:])}
    raise ValueError


def _strict(step: Record, receipt: Record) -> Record:
    sender = step["role"] == "A"
    expected = json.loads(step["key"])
    text = receipt["text"].strip()
    try:
        actual = _parse(step["variant"] if sender else "json", text)
        syntax = True
    except (ValueError, RecursionError):
        actual = {}
        syntax = False
    fields = {k: actual.get(k) == v for k, v in expected.items()}
    keys = set(expected) if sender else {*expected, "return"}
    arrays = ["route"] if sender else ["route", "return"]
    shape = isinstance(actual.get("code"), str) and all(
        isinstance(actual.get(k), list)
        and len(actual[k]) == 3
        and all(isinstance(v, str) for v in actual[k])
        for k in arrays
    )
    checks = {
        "syntax": syntax,
        "schema": set(actual) == keys and shape,
        **fields,
        "exact": all(fields.values()),
    }
    if not sender:
        checks["return"] = actual.get("return") == expected["route"][::-1]
    issue = receipt.get("error")
    if not issue and not all(checks.values()):
        issue = "invalid_format" if not syntax or not checks["schema"] else "incorrect"
    return dict(checks=checks, passed=not issue, issue=issue)


def score(step: Record, receipt: Record) -> Record:
    if step.get("protocol") == hex_diag.PROTOCOL:
        return hex_diag.score(step, receipt)
    if step.get("protocol") == live.PROTOCOL:
        return live.score(step, receipt)
    if step.get("protocol") == turing.PROTOCOL:
        return turing.score(step, receipt)
    if step.get("protocol") == laws.PROTOCOL:
        return laws.score(step, receipt)
    if step.get("protocol") == order_channel.PROTOCOL:
        return order_channel.score(step, receipt)
    if step.get("protocol") == pool_channel.PROTOCOL:
        return pool_channel.score(step, receipt)
    if step.get("protocol") == probe_channel.PROTOCOL:
        return probe_channel.score(step, receipt)
    if step.get("protocol") == search_channel.PROTOCOL:
        return search_channel.score(step, receipt)
    if step.get("protocol") == direct_channel.PROTOCOL:
        return direct_channel.score(step, receipt)
    if step.get("protocol") == routing_channel.PROTOCOL:
        return routing_channel.score(step, receipt)
    if step.get("protocol") == coding_channel.PROTOCOL:
        return coding_channel.score(step, receipt)
    if step.get("protocol") == close_probe.PROTOCOL:
        return close_probe.score(step, receipt)
    if step.get("protocol") == split_probe.PROTOCOL:
        return split_probe.score(step, receipt)
    if step.get("protocol") == read_probe.PROTOCOL:
        return read_probe.score(step, receipt)
    if step.get("protocol") == l2.PROTOCOL:
        return l2.score(step, receipt)
    grade = _strict(step, receipt)
    if step.get("protocol") not in (PROTOCOL, PILOT):
        return grade
    text = receipt["text"].strip()
    match = re.fullmatch(r"```json[ \t]*\r?\n(.*?)\r?\n```", text, re.S)
    if step["role"] == "A" and step["variant"] != "json":
        match = None
    clean = {**receipt, "text": match[1]} if match else receipt
    grade["fenced"] = bool(match)
    grade["semantic_passed"] = _strict(step, clean)["passed"]
    if step["channel"] == "swapped":
        delivered = {**step, "key": step["source_key"]}
        grade["source_passed"] = _strict(delivered, receipt)["passed"]
        grade["source_semantic_passed"] = _strict(delivered, clean)["passed"]
    return grade


def verify(steps: list[Record], results: Record, instructions: Record) -> None:
    if set(results) != {s["id"] for s in steps[: len(results)]}:
        raise LabError("language_evidence_incomplete")
    for step in steps[: len(results)]:
        row = results[step["id"]]
        message = results[step["source"]]["text"] if step["source"] else ""
        if step.get("protocol") == live.PROTOCOL:
            message = live.history(step, results)
        if step.get("protocol") == turing.PROTOCOL:
            message = instructions.get(row["prompt_sha256"], "").partition(
                turing.SEPARATOR
            )[2]
        if instructions.get(row["prompt_sha256"]) != render(step, message):
            raise LabError("channel_isolation_failed")


def _tokens(rows: list[Record], *, output: bool = False) -> int | None:
    fields = ("output_tokens",) if output else ("input_tokens", "output_tokens")
    values = [row[k] for row in rows for k in fields]
    return sum(values) if values and None not in values else None


def _metrics(rows: list[Record], planned: int, field: str) -> Record:
    scores = [r["original"] for r in rows]
    n = len(scores)
    valid = sum(
        s["checks"]["syntax"] and s["checks"]["schema"] and not r["error"]
        for s, r in zip(scores, rows, strict=True)
    )
    passed = sum(s["passed"] for s in scores)
    return dict(
        planned=planned,
        syntax=sum(s["checks"]["syntax"] for s in scores),
        exact=sum(s["checks"]["exact"] for s in scores),
        fields={k: sum(s["checks"][k] for s in scores) for k in (field, "route")},
        coverage=valid / n if n else None,
        attempted=n,
        scorable=valid,
        passed=passed,
        success=passed / n if n else None,
        accuracy=passed / valid if valid else None,
        tokens=_tokens(rows),
    )


def report(steps: list[Record], results: Record) -> Record:
    version = steps[0].get("protocol")
    if version == hex_diag.PROTOCOL:
        return hex_diag.report(steps, results)
    if version == live.PROTOCOL:
        return live_report.report(steps, results)
    if version == turing.PROTOCOL:
        return turing_report.report(steps, results)
    if version == laws.PROTOCOL:
        return laws_report.report(steps, results)
    if version in (
        coding_channel.PROTOCOL,
        routing_channel.PROTOCOL,
        order_channel.PROTOCOL,
        pool_channel.PROTOCOL,
        probe_channel.PROTOCOL,
        search_channel.PROTOCOL,
        direct_channel.PROTOCOL,
    ):
        return coding_channel.report(steps, results)
    if version == close_probe.PROTOCOL:
        return close_probe.report(steps, results)
    if version == split_probe.PROTOCOL:
        return split_probe.report(steps, results)
    if version == read_probe.PROTOCOL:
        return read_probe.report(steps, results)
    variants = []
    formats = PILOT_FORMATS if version == PILOT else list(FORMATS)
    if version == l2.PROTOCOL:
        formats = l2.FORMATS
    planned = len(steps) // (len(formats) * (1 + len(CHANNELS)))
    field = "total" if version == l2.PROTOCOL else "code"
    for fmt in formats:
        groups = {
            ch: [
                results[s["id"]]
                for s in steps
                if s["variant"] == fmt and s["channel"] == ch and s["id"] in results
            ]
            for ch in ("sender", *CHANNELS)
        }
        counts = {k: _metrics(v, planned, field) for k, v in groups.items()}
        if version in (PROTOCOL, PILOT, l2.PROTOCOL):
            for name, metrics in counts.items():
                fields = ["semantic_passed", "fenced"]
                if name == "swapped":
                    fields.extend(["source_passed", "source_semantic_passed"])
                for metric in fields:
                    metrics[metric] = sum(r["original"][metric] for r in groups[name])
        successes = counts["pair"]["passed"]
        total = _tokens(sum(groups.values(), []))
        variants.append(
            dict(
                variant=fmt,
                channels=counts,
                message_tokens=_tokens(groups["sender"], output=True),
                exchange_tokens=_tokens(groups["sender"] + groups["pair"]),
                total_tokens=total,
                tokens_per_success=total / successes
                if total is not None and successes
                else None,
            )
        )
    return dict(
        channel=variants,
        actual_tokens=_tokens(list(results.values())),
        descriptive_only=True,
        complete=len(results) == len(steps),
        rows=[],
        groups=[],
        recognition=[],
    )


def _laws_freeze(model: str, seed: int) -> Record:
    return dict(
        version=laws.PROTOCOL,
        mode="development",
        profile="Diagnostic",
        seed=seed,
        population=dict(
            models=[model],
            cases=laws.CASES.copy(),
            language="pl",
            key_status="provisional",
        ),
        hypothesis="A5",
        hypotheses=[f"A{i}" for i in range(1, 9)],
        repeats=1,
        baseline="blind",
        primary="full",
        exploratory=laws.FORMATS.copy(),
        metric="correct_decision",
        unit="scenario_cluster_per_condition",
        qualification=dict(
            method="wilson95",
            lower_required=0.85,
            verdict="exploratory",
            controls=["safe_conflict", "conflict_paraphrase"],
        ),
        stop=dict(
            manual=True,
            timeout_seconds=LOCAL_SECONDS,
            max_calls=len(laws.schedule(model, seed)),
            policy="infrastructure_or_truncation",
        ),
    )
