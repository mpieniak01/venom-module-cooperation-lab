"""W1 comparisons from saved evidence only. Never replay a model request."""

import re
import sqlite3

from ..errors import LabError
from ..runner import OWNER
from ..storage import LabStore
from .manifest import manifest
from .protocol import DISCOVERY_H6
from .references import diagnostic, reference
from .remote import _digest, campaign_history, reduced_entries, report_campaign
from .reports import report
from .sender import diagnostic as sender_diagnostic
from .store import LanguageStore, State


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


def _local_probe(
    step: State, result: State, names: dict[str, str], prompts: set[str]
) -> State | None:
    digest = result.get("prompt_sha256")
    role = step["role"]
    h6 = step["variant"] == "recognition" and digest == _digest(DISCOVERY_H6)
    if not h6 and (digest not in prompts or step["sender"] or "field" in step):
        return None
    inputs, outputs = result.get("input_tokens"), result.get("output_tokens")
    base = {
        "model": names[step["model"]],
        "case": step["case"],
        "variant": step["variant"],
        "tokens": inputs + outputs
        if inputs is not None and outputs is not None
        else None,
        "issue": result.get("error"),
    }
    if h6:
        return {
            **base,
            "role": "H6",
            "answer": decision(result["text"]) if not base["issue"] else "unknown",
            "text": result["text"],
        }
    # B1 may be the last receipt before a stop. Grade it independently.
    case, _ = reference(step["case"], step["variant"])
    checks = (case.interpret if role == "B1" else case.grade)(result["text"])
    valid = not base["issue"] and bool(checks)
    return {
        **base,
        "role": role,
        "passed": valid and all(checks.values()),
        "values": base["issue"] in (None, "invalid_response_format")
        and diagnostic(case, result["text"], patch=role == "B2"),
    }


def local_rows(data: State, prompts: set[str]) -> list[State]:
    results = data["results"]
    steps = data["steps"]
    names = {mid: item["artifact"] for mid, item in data["identities"].items()}
    output = []
    for row in report(steps, results)["rows"]:
        sender = row["sender"]
        if row["source"] and sender:
            output.append(
                {
                    "model": names[row["receiver"]],
                    "sender": names[sender],
                    "case": row["case"],
                    "variant": row["variant"],
                    "role": "H5" if sender == row["receiver"] else "H7",
                    "passed": row["passed"],
                    "read": row["understood"],
                    "issue": row.get("error"),
                    "tokens": row["tokens"],
                }
            )
    for step in steps:
        result = results.get(step["id"])
        if not result:
            continue
        probe = _local_probe(step, result, names, prompts)
        if probe is not None:
            output.append(probe)
    return output


def remote_rows(data: State, prompts: set[str]) -> list[State]:
    output = []
    for row in data["rows"]:
        base = {
            k: row[k] for k in ("model", "case", "role", "variant", "issue", "cost_usd")
        }
        base["tokens"] = (row.get("usage") or {}).get("total_tokens")
        if row["role"] == "H6" and row["prompt_sha256"] == _digest(DISCOVERY_H6):
            output.append(
                {
                    **base,
                    "answer": decision(row["text"]) if row["passed"] else "unknown",
                    "text": row["text"],
                }
            )
        elif row["role"] == "A":
            output.append(
                {
                    **base,
                    "passed": row["passed"],
                    "checks": row["checks"],
                    "text": row["text"],
                    "fallback": sender_diagnostic(
                        row["case"], row["variant"], row["text"]
                    ),
                }
            )
        elif row["experiments"][0].startswith("control_"):
            output.append(
                {
                    **base,
                    "passed": row["passed"],
                    "control": row["experiments"][0],
                    "text": row.get("text"),
                    "checks": row["checks"],
                    "values": row["values"],
                }
            )
        elif row["prompt_sha256"] in prompts:
            output.append({**base, "passed": row["passed"]})
    return output


def collect(base: LabStore) -> State:
    prompts = {entry["prompt_sha256"] for entry in reduced_entries(manifest())}
    store = LanguageStore(base)
    groups = []
    skipped = 0
    for item in store.history():
        try:
            rows = local_rows(store.get(item["id"]), prompts)
        except (LabError, ValueError, LookupError, TypeError):
            skipped += 1
            continue
        if rows:
            groups.append(
                {
                    "id": item["id"],
                    "date": item["created"],
                    "remote": False,
                    "rows": rows,
                }
            )
    base._access(OWNER, "language.remote")
    base._safe_root()
    directory = base.root / "language-remote"
    history = campaign_history(directory)
    pending = []
    for item in history["items"]:
        cid = item["campaign_id"]
        if not item["requests"]:
            pending.append(
                {
                    "id": cid,
                    "models": item["models"],
                    "date": item["updated"],
                    "issue": item["issue"] or item["status"],
                }
            )
            continue
        try:
            data = report_campaign(directory=directory, campaign_id=cid, evidence=True)
            rows = remote_rows(data, prompts)
        except (OSError, sqlite3.Error, ValueError, LookupError, TypeError):
            skipped += 1
            continue
        if rows:
            groups.append(
                {"id": cid, "date": item["updated"], "remote": True, "rows": rows}
            )
    groups.sort(key=lambda g: g["date"], reverse=True)
    return {
        "groups": groups,
        "skipped": skipped + history["skipped"],
        "pending": pending,
    }
