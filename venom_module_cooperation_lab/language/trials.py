"""Read stored W1 receipts, without regenerating or silently regrading them."""

import csv
import io
import json
import sqlite3
import time
from contextlib import closing
from typing import Any
from uuid import uuid4

from ..errors import LabError
from ..runner import OWNER
from ..storage import LabStore, _json
from . import channel, remote
from .evidence import versions
from .reports import local_issue, original_score
from .service import LanguageService, fingerprint
from .store import LanguageStore

Record = dict[str, Any]
SCHEMA = "w1-trial-v1"
INCOMPLETE = "language_evidence_incomplete"


def _remote_archive(store: LabStore, rid: str) -> tuple[Record, Record]:
    store._access(OWNER, "language.remote")
    store._safe_root()
    try:
        path = remote._path(store.root / "language-remote", rid)
        if not path.is_file():
            raise LabError("campaign_not_found", 404)
        with closing(
            sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)
        ) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT data FROM plan").fetchone()
            if not row:
                raise LabError("campaign_not_found", 404)
            plan = json.loads(row[0])
            if "versions" in plan:
                plan["instructions"] = dict(
                    db.execute("SELECT digest,content FROM instructions")
                )
            return plan, remote._saved(db)
    except remote.RemoteError as exc:
        raise LabError(str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        raise LabError("campaign_storage_error", 503) from exc


def _trial(
    source: str, rid: str, plan: Record, step: Record, receipt: Record, position: int
) -> Record:
    local = source == "local"
    digest = (receipt if local else step).get("prompt_sha256")
    prompt = plan.get("instructions", {}).get(digest)
    if "versions" in plan and (
        prompt is None or fingerprint(prompt) != digest or "original" not in receipt
    ):
        raise LabError(INCOMPLETE)
    # Whitelist measurements. Never export host configuration, headers or credentials.
    fields = (
        (
            "text",
            "raw_text",
            "stop_reason",
            "input_tokens",
            "output_tokens",
            "seconds",
            "generation_s",
            "error",
            "messages",
            "map_exact",
        )
        if local
        else ("text", "finish_reason", "usage", "cost_usd", "elapsed_ms", "receipt_id")
    )
    data = {k: receipt[k] for k in fields if k in receipt}
    record = {
        "schema": SCHEMA,
        "position": position,
        "source": source,
        "run_id": rid,
        "plan_hash": plan["digest" if local else "plan_hash"],
        "versions": plan.get("versions"),
        "research": plan.get("research"),
        "parameters": plan["parameters"],
        "step": step,
        "model_name": plan.get("identities", {})
        .get(step["model"], {})
        .get("artifact", step["model"]),
        "sender_name": plan.get("identities", {})
        .get(step.get("sender"), {})
        .get("artifact"),
        "planned": plan["calls" if local else "requests"],
        "provider": "ollama" if local else step["provider"],
        "prompt_sha256": digest,
        "instruction": prompt,
        "response": data,
        "original": receipt.get("original"),
        "comparison": receipt.get("comparison"),
    }
    return {"trial_id": fingerprint(record), **record}


def replay_trial(trial: Record) -> Record:
    """Same entry point for a saved receipt and a decoded export row."""
    payload = {
        k: v for k, v in trial.items() if k not in ("trial_id", "reviews", "snapshot")
    }
    if trial["schema"] != SCHEMA or fingerprint(payload) != trial["trial_id"]:
        raise LabError("trial_changed")
    step, data = trial["step"], trial["response"]
    if "channel" in step:
        version = step.get("protocol", channel.V1)
        if (
            trial["versions"] != channel.versions(version)
            or trial["research"]["version"] != version
        ):
            raise LabError("language_plan_changed")
        return channel.score(step, data)
    if trial["source"] == "openrouter":
        return remote._evaluate(step, data)
    # Retain transport/encoding failures, recompute assessment from the response.
    check = {
        **data,
        "error": data.get("error")
        if data.get("error") in ("invalid_queue_map", "invalid_map")
        else None,
    }
    check["error"] = local_issue(step, check, trial["parameters"]["max_new_tokens"])
    return original_score(step, check)


def _history(store: LabStore, source: str, rid: str) -> Record:
    with store._lock:
        db = store._connection()
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='language_reviews'"
        ).fetchone():
            return {}
        result: Record = {}
        for key, data in db.execute(
            "SELECT trial,data FROM language_reviews WHERE owner=?"
            " AND source=? AND run=? ORDER BY rowid",
            (OWNER, source, rid),
        ):
            result.setdefault(key, []).append(json.loads(data))
        return result


def trials(store: LabStore, source: str, rid: str) -> list[Record]:
    local = source == "local"
    if local:
        plan = LanguageStore(store).get(rid)
        LanguageService._check_scores(plan)
        saved = plan["results"]
    else:
        plan, saved = _remote_archive(store, rid)
    history = _history(store, source, rid)
    items = []
    steps = plan["steps" if local else "rows"]
    complete = len(saved) == len(steps)
    if local:
        complete = complete and plan["status"] == "completed"
    elif complete and "versions" in plan:
        scored = [
            {**s, **saved[s["key"]], **saved[s["key"]]["original"]} for s in steps
        ]
        complete = remote._status(plan, scored, None, None)[0] == "completed"
    for position, step in enumerate(steps):
        key = step["id" if local else "key"]
        if key in saved:
            item = _trial(source, rid, plan, step, saved[key], position)
            item["snapshot"] = {"receipts": len(saved), "completed": complete}
            item["reviews"] = history.get(item["trial_id"], [])
            items.append(item)
    if len(items) != len(saved):
        raise LabError(INCOMPLETE)
    return items


def review(store: LabStore, source: str, rid: str, trial_id: str) -> Record:
    operation = "language.review"
    store._access(OWNER, operation)
    item = next(
        (r for r in trials(store, source, rid) if r["trial_id"] == trial_id), None
    )
    if item is None:
        raise LabError("trial_not_found", 404)
    result = {
        "id": uuid4().hex,
        "created": time.time(),
        "scorer": item["versions"]["scorer"]
        if "channel" in item["step"]
        else versions()["scorer"],
        "score": replay_trial(item),
    }
    encoded = _json(result, store.limits.run_bytes)
    with store._lock, store._transaction(operation, len(encoded.encode()) + 16384):
        db = store._connection()
        db.execute(
            "CREATE TABLE IF NOT EXISTS language_reviews"
            " (owner TEXT,source TEXT,run TEXT,trial TEXT,data TEXT)"
        )
        if source == "local":
            # Share the local run lifetime, including rotation and automatic retention.
            LanguageStore(store).get(rid)
            db.execute(
                "CREATE TRIGGER IF NOT EXISTS language_review_cleanup"
                " AFTER DELETE ON language_runs "
                "BEGIN DELETE FROM language_reviews WHERE owner=OLD.owner"
                " AND source='local' AND run=OLD.id; END"
            )
        db.execute(
            "INSERT INTO language_reviews VALUES (?,?,?,?,?)",
            (OWNER, source, rid, trial_id, encoded),
        )
    return result


def serialize(rows: list[Record], fmt: str) -> str:
    def encode(value: Any) -> str:
        return json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        )

    if fmt == "json":
        return encode(rows)
    if fmt == "jsonl":
        return "".join(encode(row) + "\n" for row in rows)
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    if rows:
        writer.writerow(rows[0].keys())
        for row in rows:
            # JSON cells retain nulls/types and quote formula-like user text.
            writer.writerow(encode(value) for value in row.values())
    return out.getvalue()
