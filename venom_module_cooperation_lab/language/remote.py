"""W1 offline plans and durable replay. The host owns access and billing."""

import asyncio
import hashlib
import json
import re
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, TypedDict, Unpack

from ..storage import RECEIPT_FILES
from . import sender
from .cases import PAIRED
from .evidence import decision, versions
from .manifest import manifest
from .notation import serialize
from .protocol import DISCOVERY_H6
from .references import diagnostic, reference
from .reports import response_issue
from .research import freeze, outcome, reached_limit

Record = dict[str, Any]
Quote = Callable[..., Record]
VerifyLimit = Callable[..., str | None]
Execute = Callable[..., Awaitable[Record]]
FORMAT_POLICY = "strict-pilot-two-consecutive-v1"
_LIMIT = 192
_PARAMS = {"max_tokens": _LIMIT, "temperature": 0.0}


class RemoteError(ValueError):
    """Stable public code for the host. Never includes model text or secrets."""


def receipt_id(model: str, ticket: str) -> str:
    """Stable 32-character ID required by the archived R2b contract."""
    return _digest(["r2b-v1", model, ticket])[:32]


def _digest(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _usd(value: str) -> Decimal:
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError) as exc:
        raise RemoteError("invalid_usd") from exc
    if not amount.is_finite() or amount < 0:
        raise RemoteError("invalid_usd")
    return amount


def _estimate(rows: list[Record]) -> Decimal:
    return sum((_usd(row["estimated_usd"]) for row in rows), Decimal(0))


def reduced_entries(entries: list[dict[str, str]]) -> list[dict[str, str]]:
    return [
        item
        for item in entries
        if item["experiment"] == "notation"
        and item["case"] in ("paired_pools_a", "paired_latency_a", "paired_retention_a")
        and (
            item["variant"] in ("bench_json", "bench_toon", "bench_tron")
            or (item["role"] == "B2" and item["variant"] in ("bench_map", "bench_en"))
        )
    ]


def control_prompt(text: str) -> str:
    instruction, separator, message = text.partition("\nMessage:\n")
    if not separator:
        raise RemoteError("invalid_control_manifest")
    return (
        instruction
        + "\nExample output for an unrelated task with three colors:\nred blue green"
        + separator
        + message
    )


def control_entry(entries: list[dict[str, str]], b1_control: str) -> dict[str, str]:
    fmt = "json" if b1_control.startswith("json_") else "tron"
    entries = [
        r
        for r in entries
        if r["experiment"] == "notation"
        and r["case"] == "paired_pools_b"
        and r["variant"] == "bench_" + fmt
        and r["role"] == "B1"
    ]
    if len(entries) != 1:
        raise RemoteError("invalid_control_manifest")
    row = entries[0]
    text = row["user"]
    if b1_control.endswith("_aligned"):
        values = PAIRED[row["case"]]
        keys = list(values)
        i, j = keys.index("export_csv"), keys.index("render")
        keys[i], keys[j] = keys[j], keys[i]
        original = serialize(values, fmt)
        if not text.endswith(original):
            raise RemoteError("invalid_control_manifest")
        text = text.removesuffix(original) + serialize(
            {k: values[k] for k in keys}, fmt
        )
    if b1_control == "example":
        text = control_prompt(text)
    row.update(
        user=text, prompt_sha256=_digest(text), experiment="control_" + b1_control
    )
    return row


def _verified_entries(reduced: bool) -> list[dict[str, str]]:
    entries = manifest()
    # Pin the offline export audited with the independent notation libraries.
    data = json.dumps(entries, ensure_ascii=False, indent=2) + "\n"
    if hashlib.sha256(data.encode()).hexdigest() != (
        "9f1c179f358f5c752a13ddfef48992538071c7caaa5fe87f984a7e8b842805f0"
    ):
        raise RemoteError("unverified_manifest")
    if reduced:
        entries = reduced_entries(entries)
        if len(entries) != 24 or len({e["prompt_sha256"] for e in entries}) != 24:
            raise RemoteError("invalid_reduced_manifest")
    return entries


def _campaign_entries(
    independent: bool,
    reduced: bool,
    discovery: bool,
    b1_control: str | None,
    sender_probe: str | None,
) -> list[dict[str, str]]:
    entries = _verified_entries(reduced)
    if b1_control is not None:
        if (
            b1_control
            not in ("plain", "example", "json_plain", "json_aligned", "tron_aligned")
            or reduced
            or independent
            or discovery
        ):
            raise RemoteError("invalid_control_mode")
        entries = [control_entry(entries, b1_control)]
    if sender_probe is not None:
        if (
            sender_probe not in sender.PROBES
            or b1_control
            or independent
            or discovery
            or reduced
        ):
            raise RemoteError("invalid_sender_mode")
        entry = sender.request(sender_probe)
        entries = [{**entry, "prompt_sha256": _digest(entry["user"])}]
    if discovery:
        if reduced or independent:
            raise RemoteError("invalid_discovery_mode")
        entries = [
            {
                "experiment": "discovery",
                "case": "h6",
                "variant": "recognition",
                "role": "H6",
                "user": DISCOVERY_H6,
                "prompt_sha256": _digest(DISCOVERY_H6),
            }
        ]

    return entries


def _quote_model(
    model: str,
    quote: Quote,
    entries: list[dict[str, str]],
    params: Record,
    providers: dict[str, str],
    calls: dict[str, Record],
    independent: bool,
    single: bool,
) -> None:
    pilot = True
    for item in entries:
        request = {"model": model, "user": item["user"], **params}
        offer = quote(**request)
        provider = offer["provider"]
        if not provider or providers.setdefault(model, provider) != provider:
            raise RemoteError("unstable_route")
        key = _digest(
            [
                request,
                provider,
                offer["quote_hash"],
                item["experiment"] if independent else None,
            ]
        )
        if key in calls:
            calls[key]["experiments"].append(item["experiment"])
            continue

        sample = single or (pilot and item["role"] == "B2")
        calls[key] = {
            **{k: item[k] for k in ("case", "variant", "role", "prompt_sha256")},
            "key": key,
            "pilot": sample,
            "experiments": [item["experiment"]],
            "model": model,
            "provider": provider,
            "quote_hash": offer["quote_hash"],
            "estimated_usd": str(_usd(offer["estimated_usd"])),
        }
        if sample:
            pilot = False


def plan_campaign(
    *,
    models: list[str],
    quote: Quote,
    research: Record | None = None,
    independent: bool = False,
    reduced: bool = False,
    discovery: bool = False,
    b1_control: str | None = None,
    sender_probe: str | None = None,
) -> Record:
    if not 1 <= len(models) <= 2 or len(set(models)) != len(models):
        raise RemoteError("invalid_models")
    providers: dict[str, str] = {}
    calls: dict[str, Record] = {}

    entries = _campaign_entries(
        independent, reduced, discovery, b1_control, sender_probe
    )
    params: Record = _PARAMS.copy()
    if discovery:
        params["max_tokens"] = 768
    single = sender_probe is not None or b1_control is not None or discovery
    for model in models:
        _quote_model(
            model, quote, entries, params, providers, calls, independent, single
        )
    rows = list(calls.values())
    samples = [r for r in rows if r["pilot"]]
    # Reuse planned calls as early checks, without paying for extra probes.
    sizes = {e["prompt_sha256"]: len(e["user"].encode()) for e in entries}
    first = samples.copy()
    for role in () if single else ("B1", "B2"):
        for model in models:
            candidates = (
                r
                for r in rows
                if r["model"] == model and r["role"] == role and not r["pilot"]
            )
            first.append(max(candidates, key=lambda r: sizes[r["prompt_sha256"]]))
    rows = first + [r for r in rows if r not in first]
    result: Record = {
        "versions": versions(),
        "rows": rows,
        "requests": len(rows),
        "estimated_usd": str(_estimate(rows)),
        "pilot_requests": len(samples),
        "pilot_estimated_usd": str(_estimate(samples)),
        "providers": providers,
        "independent": independent,
        "parameters": params,
    }
    if reduced:
        result["reduced"] = True
        # Bind the stop rule to the approved quote. Older archives stay strict.
        result["format_policy"] = FORMAT_POLICY
    try:
        result["research"] = freeze(
            rows,
            models,
            research,
            policy=result.get("format_policy", "remote-first-error-v1"),
        )
    except ValueError as exc:
        raise RemoteError("invalid_research_protocol") from exc
    return {**result, "plan_hash": _digest(result)}


def _path(directory: Path, campaign_id: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", campaign_id):
        raise RemoteError("invalid_campaign_id")
    folder = directory / campaign_id
    if (
        directory.is_symlink()
        or folder.is_symlink()
        or any((folder / name).is_symlink() for name in RECEIPT_FILES)
    ):
        raise RemoteError("invalid_campaign_directory")
    return folder / "receipts.sqlite"


def _saved(db: sqlite3.Connection) -> dict[str, Record]:
    saved = {
        k: json.loads(v)
        for k, v in db.execute("SELECT id,result FROM calls WHERE result IS NOT NULL")
    }
    if _has_instructions(db) and any(
        not isinstance(r.get("original"), dict) for r in saved.values()
    ):
        raise RemoteError("language_evidence_incomplete")
    return saved


def _has_instructions(db: sqlite3.Connection) -> bool:
    return (
        db.execute("SELECT 1 FROM sqlite_master WHERE name='instructions'").fetchone()
        is not None
    )


def _total(values: list[int | None]) -> int | None:
    if not values or None in values:
        return None
    return sum(v for v in values if v is not None)


def _summary(rows: list[Record]) -> Record:
    cost = sum((_usd(r["cost_usd"]) for r in rows), Decimal(0))
    passed = sum(r["passed"] for r in rows)
    return {
        "requests": len(rows),
        "passed": passed,
        "elapsed_ms": _total([r.get("elapsed_ms") for r in rows]),
        "usage": {
            name: _total([(r.get("usage") or {}).get(name) for r in rows])
            for name in ("prompt_tokens", "completion_tokens", "total_tokens")
        }
        | {
            name: _total(
                [((r.get("usage") or {}).get(group) or {}).get(name) for r in rows]
            )
            for group, name in (
                ("prompt_tokens_details", "cached_tokens"),
                ("completion_tokens_details", "reasoning_tokens"),
            )
        },
        "cost_usd": str(cost),
        "usd_per_success": str(cost / passed) if passed else None,
    }


def _score(row: Record, result: Record) -> Record:
    original = result.get("original")
    if original is None:
        original = _evaluate(row, result)
    return {
        **row,
        **{k: v for k, v in result.items() if k not in ("text", "original")},
        **original,
    }


def _evaluate(row: Record, result: Record) -> Record:
    extra: Record = {}
    discovery = row["role"] == "H6"
    if row["role"] == "A":
        checks = sender.grade(row["case"], row["variant"], result["text"])
        extra["fallback"] = sender.diagnostic(
            row["case"], row["variant"], result["text"]
        )
    elif discovery:
        checks = {"received": bool(result["text"].strip())}
        extra["answer"] = decision(result["text"])
    else:
        case, _ = reference(row["case"], row["variant"])
        grade = case.grade if row["role"] == "B2" else case.interpret
        checks = grade(result["text"])
        if row["experiments"][0].startswith("control_"):
            extra["values"] = diagnostic(case, result["text"], patch=False)
    usage = result.get("usage") or {}
    issue = response_issue(
        result["text"],
        result.get("finish_reason"),
        usage.get("completion_tokens"),
        768 if discovery else _LIMIT,
        usage.get("prompt_tokens"),
    )
    if not issue and not discovery and not checks.get("format"):
        issue = "invalid_response_format"
    return {
        **extra,
        "checks": checks,
        "issue": issue,
        "passed": issue is None and bool(checks) and all(checks.values()),
    }


def _blocking_issue(plan: Record, rows: list[Record]) -> str | None:
    previous: set[str] = set()
    for row in rows:
        issue = row["issue"]
        model = row["model"]
        if not issue:
            previous.discard(model)
            continue
        if (
            issue != "invalid_response_format"
            or plan.get("format_policy") != FORMAT_POLICY
            or row["pilot"]
            or model in previous
        ):
            return str(issue)
        previous.add(model)
    if reached_limit(plan, len(rows)):
        return "research_limit_reached"
    return None


def campaign_history(directory: Path) -> Record:
    items = []
    skipped = 0
    if directory.is_dir() and not directory.is_symlink():
        for folder in directory.iterdir():
            try:
                path = _path(directory, folder.name)
                if not path.is_file():
                    continue
                report = report_campaign(directory=directory, campaign_id=folder.name)
                items.append(
                    {
                        "updated": path.stat().st_mtime,
                        "roles": list(report["by_role"]),
                        **{
                            key: report[key]
                            for key in (
                                "campaign_id",
                                "models",
                                "planned",
                                "status",
                                "issue",
                                "requests",
                                "passed",
                                "format_errors",
                                "resumable",
                                "cost_usd",
                                "usage",
                                "discovery",
                            )
                        },
                    }
                )
            except (
                ValueError,
                OSError,
                sqlite3.Error,
                LookupError,
                TypeError,
                AttributeError,
                ArithmeticError,
            ):
                skipped += 1
    items.sort(key=lambda item: item["updated"], reverse=True)
    return {"items": items, "skipped": skipped}


def _status(
    plan: Record,
    rows: list[Record],
    pending: tuple[str] | None,
    failure: tuple[str] | None,
) -> tuple[str, str | None]:
    issue = _blocking_issue(plan, rows)
    status = "stopped"
    if pending:
        status = "pending"
        if failure:
            issue = failure[0]
    elif issue or any(_usd(r["cost_usd"]) > _usd(r["estimated_usd"]) for r in rows):
        status = "blocked"
        issue = issue or "estimate_exceeded"
    elif len(rows) == plan["requests"]:
        status = "completed"
    elif len(rows) == plan["pilot_requests"] and all(r["pilot"] for r in rows):
        status = "pilot_complete"

    return status, issue


def _resumable(
    plan: Record,
    rows: list[Record],
    pending: tuple[str] | None,
    failure: tuple[str] | None,
    replacement: tuple[str, str, str] | None,
) -> bool:
    # Eligibility is provisional. The operator must refresh the quote and the
    # host must verify any rate limit before a replacement can be approved.
    return bool(
        plan.get("reduced")
        and not plan["independent"]
        and len(rows) < plan["requests"]
        and (not pending or (not replacement and failure == ("openrouter_http_429",)))
        and not _blocking_issue({**plan, "format_policy": FORMAT_POLICY}, rows)
        and all(_usd(r["cost_usd"]) <= _usd(r["estimated_usd"]) for r in rows)
    )


def _call_id(
    campaign_id: str, key: str, replacement: tuple[str, str, str] | None
) -> str:
    if replacement and replacement[0] == key:
        key += ":replacement"
    return _request_id(campaign_id, key)


def _load_instructions(db: sqlite3.Connection, plan: Record) -> None:
    plan["instructions"] = dict(db.execute("SELECT digest, content FROM instructions"))
    if any(_digest(text) != key for key, text in plan["instructions"].items()) or any(
        row["prompt_sha256"] not in plan["instructions"] for row in plan["rows"]
    ):
        raise RemoteError("language_evidence_incomplete")


def _pending_failure(
    db: sqlite3.Connection, pending: tuple[str] | None
) -> tuple[str] | None:
    if (
        not pending
        or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='failures'"
        ).fetchone()
    ):
        return None
    return db.execute("SELECT code FROM failures WHERE id=?", pending).fetchone()


def report_campaign(
    *, directory: Path, campaign_id: str, evidence: bool = False
) -> Record:
    path = _path(directory, campaign_id)
    if not path.is_file():
        raise RemoteError("campaign_not_found")
    with closing(
        sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='plan'").fetchone():
            raise RemoteError("campaign_not_found")
        plan = json.loads(db.execute("SELECT data FROM plan").fetchone()[0])
        if evidence and "versions" in plan:
            _load_instructions(db, plan)
        saved = _saved(db)
        replacement = _replacement(db)
        pending = db.execute("SELECT id FROM calls WHERE result IS NULL").fetchone()
        failure = _pending_failure(db, pending)
    rows = [
        _score(row, saved[row["key"]]) for row in plan["rows"] if row["key"] in saved
    ]
    if evidence:
        for row in rows:
            row["text"] = saved[row["key"]]["text"]

    status, issue = _status(plan, rows, pending, failure)
    resumable = _resumable(plan, rows, pending, failure, replacement)
    study: Record = {}
    if "research" in plan:
        study["research"] = plan["research"]
        study["outcome"] = outcome(
            plan["research"],
            rows,
            completed=status == "completed",
            done=len(rows),
            errors=sum(bool(r["issue"]) for r in rows),
        )
    return dict(
        **study,
        **({"versions": plan["versions"]} if "versions" in plan else {}),
        **(
            {"instructions": plan["instructions"]}
            if evidence and "instructions" in plan
            else {}
        ),
        campaign_id=campaign_id,
        resumable=resumable,
        models=list(plan["providers"]),
        planned=plan["requests"],
        format_errors=sum(r["issue"] == "invalid_response_format" for r in rows),
        discovery=plan["rows"][0]["role"] == "H6",
        plan_hash=plan["plan_hash"],
        status=status,
        issue=issue,
        rate_limit_receipt=replacement[1] if replacement else None,
        rate_limit_reserved_usd=replacement[2] if replacement else None,
        pending_request_id=_call_id(campaign_id, pending[0], replacement)
        if pending
        else None,
        rows=rows,
        **_summary(rows),
        by_role={
            role: _summary([r for r in rows if r["role"] == role])
            for role in dict.fromkeys(r["role"] for r in plan["rows"])
        },
        by_variant=[
            dict(
                experiment=exp,
                model=model,
                role=role,
                variant=variant,
                **_summary(
                    [
                        r
                        for r in rows
                        if exp in r["experiments"]
                        and (r["model"], r["role"], r["variant"])
                        == (model, role, variant)
                    ]
                ),
            )
            for exp, model, role, variant in sorted(
                {
                    (e, r["model"], r["role"], r["variant"])
                    for r in rows
                    for e in r["experiments"]
                }
            )
        ],
    )


def _request_id(campaign_id: str, key: str) -> str:
    return _digest([campaign_id, key])[:32]


def _unversioned(plan: Record) -> Record:
    old = {
        k: v for k, v in plan.items() if k not in ("plan_hash", "versions", "research")
    }
    return {**old, "plan_hash": _digest(old)}


def _comparable(plan: Record, stored: Record) -> Record:
    if "research" in stored:
        return plan
    if plan["research"]["mode"] != "development":
        raise RemoteError("campaign_plan_changed")
    if "versions" not in stored:
        return _unversioned(plan)
    prior = {k: v for k, v in plan.items() if k not in ("research", "plan_hash")}
    return {**prior, "plan_hash": _digest(prior)}


def _legacy_hash(plan: Record) -> str:
    return _digest(
        {k: v for k, v in plan.items() if k not in {"format_policy", "plan_hash"}}
    )


def _verified_reservation(
    verify: VerifyLimit | None, row: Record, receipt: str
) -> Decimal:
    if verify is None:
        raise RemoteError("openrouter_host_upgrade_required")
    amount = verify(
        request_id=receipt, model=row["model"], quote_hash=row["quote_hash"]
    )
    if amount is None:
        raise RemoteError("unresolved_request")
    return _usd(amount)


def _resume_hash(
    campaign: str, plan: Record, keys: set[str], receipt: str | None
) -> str:
    # Bind approval to this campaign and the exact missing set. A fresh run
    # cannot accidentally consume a quote for a partially completed one.
    return _digest(["resume-v1", campaign, plan["plan_hash"], sorted(keys), receipt])


def resume_quote(
    directory: Path, campaign: str, plan: Record, verify: VerifyLimit | None
) -> Record:
    report = report_campaign(directory=directory, campaign_id=campaign)
    if not report["resumable"]:
        raise RemoteError("campaign_not_resumable")
    comparable = _comparable(plan, report)
    if report["plan_hash"] not in (comparable["plan_hash"], _legacy_hash(comparable)):
        raise RemoteError("campaign_plan_changed")
    saved = {r["key"] for r in report["rows"]}
    missing = [r for r in plan["rows"] if r["key"] not in saved]
    receipt = report["pending_request_id"]
    reserved = _usd(report["rate_limit_reserved_usd"] or "0")
    if receipt:
        if not missing or _request_id(campaign, missing[0]["key"]) != receipt:
            raise RemoteError("unresolved_request")
        reserved = _verified_reservation(verify, missing[0], receipt)
    # Count the original hold, but use any budget saved on completed calls.
    remaining = _estimate(missing)
    limit = max(
        _usd(plan["estimated_usd"]), _usd(report["cost_usd"]) + remaining + reserved
    )
    return {
        **plan,
        "plan_hash": _resume_hash(campaign, plan, saved, receipt),
        "remaining_requests": len(missing),
        "remaining_usd": format(remaining, "f"),
        "replace_429": receipt,
        "rate_limit_reserved_usd": format(reserved, "f"),
        "max_requests": plan["requests"]
        + int(bool(receipt or report["rate_limit_receipt"])),
        "max_usd": format(limit, "f"),
    }


def _replace_rate_limit(
    db: sqlite3.Connection,
    plan: Record,
    campaign: str,
    receipt: str,
    verify: VerifyLimit | None,
) -> None:
    pending = db.execute("SELECT id FROM calls WHERE result IS NULL").fetchone()
    if not pending or _request_id(campaign, pending[0]) != receipt:
        raise RemoteError("unresolved_request")
    key = pending[0]
    row = next(r for r in plan["rows"] if r["key"] == key)
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='failures'"
    ).fetchone() or db.execute(
        "SELECT code FROM failures WHERE id=?", (key,)
    ).fetchone() != ("openrouter_http_429",):
        raise RemoteError("unresolved_request")
    reserved = _verified_reservation(verify, row, receipt)
    # Keep both the original host reservation and a durable audit record.
    db.execute(
        "CREATE TABLE rate_limit(id TEXT PRIMARY KEY, receipt TEXT, reserved TEXT)"
    )
    db.execute("INSERT INTO rate_limit VALUES (?,?,?)", (key, receipt, str(reserved)))
    db.execute("DELETE FROM failures WHERE id=?", (key,))
    db.execute("DELETE FROM calls WHERE id=? AND result IS NULL", (key,))


def _replacement(db: sqlite3.Connection) -> tuple[str, str, str] | None:
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='rate_limit'").fetchone():
        return db.execute("SELECT id,receipt,reserved FROM rate_limit").fetchone()
    return None


def _persist_plan(
    db: sqlite3.Connection,
    plan: Record,
    stage: str,
    resume_hash: str | None,
    instructions: dict[str, str],
) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS plan(data TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,result TEXT)")
    previous = db.execute("SELECT data FROM plan").fetchone()
    if previous is None:
        if stage != "pilot":
            raise RemoteError("pilot_required")
        db.execute("INSERT INTO plan VALUES (?)", (json.dumps(plan),))
        db.execute(
            "CREATE TABLE instructions(digest TEXT PRIMARY KEY, content TEXT NOT NULL)"
        )
        db.executemany("INSERT INTO instructions VALUES (?,?)", instructions.items())
        return
    stored = json.loads(previous[0])
    if (
        "versions" in stored
        and dict(db.execute("SELECT digest,content FROM instructions")) != instructions
    ):
        raise RemoteError("campaign_plan_changed")
    comparable = _comparable(plan, stored)
    if stored != comparable:
        # A newly approved full resume may only add the format stop rule.
        legacy = dict(comparable)
        policy = legacy.pop("format_policy", None)
        legacy.pop("plan_hash")
        legacy["plan_hash"] = _legacy_hash(comparable)
        if "research" in stored or stage != "full" or not policy or stored != legacy:
            raise RemoteError("campaign_plan_changed")
        if not resume_hash:
            raise RemoteError("campaign_not_approved")
        # Preserve the original approval. Any guard below rolls this back.
        db.execute("CREATE TABLE prior_plan(data TEXT NOT NULL)")
        db.execute("INSERT INTO prior_plan VALUES (?)", previous)
        db.execute("UPDATE plan SET data=?", (json.dumps(comparable),))


def _check_replacement_budget(
    plan: Record,
    saved: dict[str, Record],
    stage: str,
    reserved: str,
    max_usd: str,
    max_requests: int,
) -> None:
    # A previous resume can commit the reservation and stop before sending.
    # Even a pilot-only retry must account for the original host hold.
    rows = _stage_rows(plan, stage)
    total = _usd(reserved)
    for row in rows:
        prior = saved.get(row["key"])
        total += _usd(prior["cost_usd"] if prior is not None else row["estimated_usd"])
    if total > _usd(max_usd) or max_requests < len(rows) + 1:
        raise RemoteError("replacement_limit")


def _check_receipts(
    plan: Record,
    saved: dict[str, Record],
    stage: str,
    resume_hash: str | None,
    replacement: tuple[str, str, str] | None,
    max_usd: str,
    max_requests: int,
) -> None:
    if replacement:
        _check_replacement_budget(
            plan, saved, stage, replacement[2], max_usd, max_requests
        )
    if any(
        _usd(saved[r["key"]]["cost_usd"]) > _usd(r["estimated_usd"])
        for r in plan["rows"]
        if r["key"] in saved
    ):
        raise RemoteError("estimate_exceeded")
    scored = [_score(r, saved[r["key"]]) for r in plan["rows"] if r["key"] in saved]
    if issue := _blocking_issue(plan, scored):
        raise RemoteError(issue)
    # Resume runs pilots first in manifest order, with the same strict
    # pilot stop rule. A normal full run still requires all pilot receipts.
    if (
        stage == "full"
        and not resume_hash
        and any(row["pilot"] and row["key"] not in saved for row in plan["rows"])
    ):
        raise RemoteError("pilot_required")


def _prepare(
    db: sqlite3.Connection,
    plan: Record,
    stage: str,
    campaign: str,
    replace_429: str | None,
    max_requests: int,
    max_usd: str,
    verify: VerifyLimit | None,
    resume_hash: str | None,
    instructions: dict[str, str],
) -> dict[str, Record]:
    with db:
        db.execute("BEGIN IMMEDIATE")

        _persist_plan(db, plan, stage, resume_hash, instructions)
        if replace_429:
            if stage != "full" or not plan.get("reduced") or _replacement(db):
                raise RemoteError("unresolved_request")
            if not resume_hash:
                raise RemoteError("campaign_not_approved")
            _replace_rate_limit(db, plan, campaign, replace_429, verify)
        if db.execute("SELECT 1 FROM calls WHERE result IS NULL").fetchone():
            raise RemoteError("unresolved_request")
        saved = _saved(db)
        if resume_hash and resume_hash != _resume_hash(
            campaign, plan, set(saved), replace_429
        ):
            raise RemoteError("campaign_not_approved")
        replacement = _replacement(db)

        _check_receipts(
            plan, saved, stage, resume_hash, replacement, max_usd, max_requests
        )
        return saved


def _reserve(db: sqlite3.Connection, key: str) -> None:
    # Commit before the first await. A crash or uncertain send blocks all replays.
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM calls WHERE result IS NULL OR id=?", (key,)
        ).fetchone():
            raise RemoteError("concurrent_or_pending")
        db.execute("INSERT INTO calls(id) VALUES (?)", (key,))


class _RunOptions(TypedDict, total=False):
    research: Record | None
    approve_series: bool
    verify_limit: VerifyLimit | None
    replace_429: str | None
    independent: bool
    reduced: bool
    discovery: bool
    b1_control: str | None
    sender_probe: str | None
    stage: str
    space: Callable[[int], None]
    stop: Callable[[], bool]


@dataclass(frozen=True, kw_only=True)
class _Settings:
    research: Record | None = None
    approve_series: bool = False
    verify_limit: VerifyLimit | None = None
    replace_429: str | None = None
    independent: bool = False
    reduced: bool = False
    discovery: bool = False
    b1_control: str | None = None
    sender_probe: str | None = None
    stage: str = "pilot"
    space: Callable[[int], None] = lambda size: None
    stop: Callable[[], bool] = lambda: False


def _stage_rows(plan: Record, stage: str) -> list[Record]:
    return [r for r in plan["rows"] if stage == "full" or r["pilot"]]


def _approved_rows(
    plan: Record,
    stage: str,
    reduced: bool,
    approved_hash: str,
    approve_series: bool,
    max_requests: int,
    max_usd: str,
) -> tuple[list[Record], str | None]:
    resume_hash = (
        approved_hash
        if stage == "full" and reduced and plan["plan_hash"] != approved_hash
        else None
    )
    if stage not in ("pilot", "full") or (
        not resume_hash and plan["plan_hash"] != approved_hash
    ):
        raise RemoteError("campaign_not_approved")
    rows = _stage_rows(plan, stage)
    approved_rows = plan["rows"] if approve_series else rows
    if type(max_requests) is not int or len(approved_rows) > max_requests:
        raise RemoteError("request_limit")
    if _estimate(approved_rows) > _usd(max_usd):
        raise RemoteError("usd_limit")

    return rows, resume_hash


def _prompts(
    b1_control: str | None, sender_probe: str | None, discovery: bool
) -> dict[str, str]:
    entries = manifest()
    if b1_control:
        entries = [control_entry(entries, b1_control)]
    if sender_probe:
        entry = sender.request(sender_probe)
        entries = [{**entry, "prompt_sha256": _digest(entry["user"])}]
    prompts = {r["prompt_sha256"]: r["user"] for r in entries}
    if discovery:
        prompts[_digest(DISCOVERY_H6)] = DISCOVERY_H6

    return prompts


def _record_failure(db: sqlite3.Connection, key: str, exc: Exception) -> None:
    if getattr(exc, "openrouter_not_sent", False) is True:
        with db:
            db.execute("DELETE FROM calls WHERE id=?", (key,))
    else:
        detail = getattr(exc, "detail", None)
        if isinstance(detail, str) and re.fullmatch(
            r"openrouter_http_[45]\d{2}", detail, re.ASCII
        ):
            with db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS failures("
                    "id TEXT PRIMARY KEY, code TEXT)"
                )
                db.execute("INSERT INTO failures VALUES (?,?)", (key, detail))


async def _execute_row(
    db: sqlite3.Connection,
    row: Record,
    rid: str,
    campaign_id: str,
    execute: Execute,
    prompts: dict[str, str],
    plan: Record,
    space: Callable[[int], None],
) -> Record:
    key = row["key"]
    space(16384)
    _reserve(db, key)
    try:
        result = await execute(
            model=row["model"],
            user=prompts[row["prompt_sha256"]],
            request_id=rid,
            campaign_id=campaign_id,
            quote_hash=row["quote_hash"],
            **plan["parameters"],
        )
    except Exception as exc:
        _record_failure(db, key, exc)
        raise
    if (
        result["receipt_id"] != rid
        or result["provider"] != row["provider"]
        or result["model"] != row["model"]
        or not isinstance(result["text"], str)
    ):
        raise RemoteError("invalid_execution_receipt")
    cost = _usd(result["cost_usd"])
    if _has_instructions(db):
        result = {**result, "original": _evaluate(row, result)}
    encoded = json.dumps(result, allow_nan=False)
    space(len(encoded.encode()) + 8192)
    with db:
        db.execute(
            "UPDATE calls SET result=? WHERE id=?",
            (encoded, key),
        )
    if cost > _usd(row["estimated_usd"]):
        raise RemoteError("estimate_exceeded")

    return _score(row, result)


async def run_campaign(
    *,
    directory: Path,
    campaign_id: str,
    models: list[str],
    quote: Quote,
    execute: Execute,
    approved_hash: str,
    max_usd: str,
    max_requests: int,
    **options: Unpack[_RunOptions],
) -> Record:
    settings = _Settings(**options)
    stage = settings.stage
    space = settings.space
    plan = await asyncio.to_thread(
        plan_campaign,
        models=models,
        quote=quote,
        research=settings.research,
        independent=settings.independent,
        reduced=settings.reduced,
        discovery=settings.discovery,
        b1_control=settings.b1_control,
        sender_probe=settings.sender_probe,
    )

    rows, resume_hash = _approved_rows(
        plan,
        stage,
        settings.reduced,
        approved_hash,
        settings.approve_series,
        max_requests,
        max_usd,
    )
    prompts = _prompts(settings.b1_control, settings.sender_probe, settings.discovery)
    path = _path(directory, campaign_id)
    # The approved rows bind these exact texts by their individual hashes.
    instructions = {
        r["prompt_sha256"]: prompts[r["prompt_sha256"]] for r in plan["rows"]
    }
    if any(_digest(text) != key for key, text in instructions.items()):
        raise RemoteError("campaign_plan_changed")
    space(len(json.dumps([plan, instructions]).encode()) + 32768)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if stage == "full" and not path.is_file():
        raise RemoteError("pilot_required")
    with closing(sqlite3.connect(path)) as db:
        saved = _prepare(
            db,
            plan,
            stage,
            campaign_id,
            settings.replace_429,
            max_requests,
            max_usd,
            settings.verify_limit,
            resume_hash,
            instructions,
        )
        replacement = _replacement(db)
        scored = [_score(r, saved[r["key"]]) for r in rows if r["key"] in saved]
        for row in rows:
            key = row["key"]
            if key in saved:
                continue
            if settings.stop():
                break

            rid = _call_id(campaign_id, key, replacement)
            scored.append(
                await _execute_row(
                    db, row, rid, campaign_id, execute, prompts, plan, space
                )
            )
            if reached_limit(plan, len(scored)) or (
                scored[-1]["issue"] and _blocking_issue(plan, scored)
            ):
                break
    return report_campaign(directory=directory, campaign_id=campaign_id)
