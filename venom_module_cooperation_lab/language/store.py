"""Private SAL snapshots. Share the lab quota, retention and policy guards."""

import json
import time
from typing import Any

from ..errors import LabError
from ..runner import OWNER
from ..storage import LabStore, _identifier, _json

State = dict[str, Any]
SAVE_OPERATION = "language.save"


class LanguageStore:
    def __init__(self, base: LabStore):
        self.base = base

    def exists(self) -> bool:
        self.base._access(OWNER, "language.read")
        return bool(
            self.base._connection()
            .execute("SELECT 1 FROM sqlite_master WHERE name='language_runs'")
            .fetchone()
        )

    def recover(self) -> None:
        with self.base._lock:
            if self.exists():
                with self.base._transaction("language.recover", reclaim=True):
                    self.base._connection().execute(
                        "UPDATE language_runs SET status='stopped' "
                        "WHERE status IN ('running','stopping')"
                    )

    def completed_for(self, model: str) -> list[State]:
        """Campaign matching is independent of the UI's recent-history limit."""
        with self.base._lock:
            if not self.exists():
                return []
            rows = self.base._connection().execute(
                "SELECT id,config FROM language_runs WHERE owner=? "
                "AND status='completed' "
                "AND json_extract(config,'$.models[0]')=? ORDER BY created DESC,id",
                (OWNER, model),
            )
            return [
                {"id": row["id"], "config": json.loads(row["config"])} for row in rows
            ]

    def history(self, *, with_names: bool = False) -> list[State]:
        with self.base._lock:
            if not self.exists():
                return []
            projection = (
                "id,created,status,config,"
                "json_extract(state, '$.campaign.request.goal') AS campaign_goal"
            )
            if with_names:
                projection += ",json_extract(state, '$.identities') AS identities"
            rows = self.base._connection().execute(
                f"SELECT {projection} FROM language_runs WHERE owner=? "
                "ORDER BY created DESC LIMIT 100",
                (OWNER,),
            )
            items = [{**dict(row), "config": json.loads(row["config"])} for row in rows]
            if with_names:
                for item in items:
                    identities = json.loads(item.pop("identities") or "{}")
                    item["model_names"] = {
                        mid: identity["artifact"]
                        for mid, identity in identities.items()
                        if identity.get("artifact")
                    }
            return items

    def find(self, value: str, *, by_key: bool = False) -> State | None:
        _identifier(value)
        with self.base._lock:
            if not self.exists():
                return None
            field = "request_key" if by_key else "id"
            row = (
                self.base._connection()
                .execute(
                    "SELECT state,status FROM language_runs "
                    f"WHERE {field}=? AND owner=?",
                    (value, OWNER),
                )
                .fetchone()
            )
            if row:
                return {**json.loads(row["state"]), "status": row["status"]}
            return None

    def get(self, rid: str) -> State:
        row = self.find(rid)
        if row is None:
            raise LabError("language_run_not_found", 404)
        return row

    def save(self, state: State, *, key: str | None = None) -> None:
        base = self.base
        base._access(OWNER, SAVE_OPERATION)
        # Leave space for the terminal status and error on the last good snapshot.
        reserve = 128 if state["status"] in {"running", "stopping"} else 0
        text = _json(state, base.limits.run_bytes - reserve)
        with base._lock, base._transaction(SAVE_OPERATION, len(text.encode()) + 8192):
            db = base._connection()
            if key is not None:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS language_runs (id TEXT PRIMARY KEY,"
                    "owner TEXT, request_key TEXT UNIQUE, created REAL, status TEXT,"
                    "config TEXT, state TEXT)"
                )
                db.execute(
                    "DELETE FROM language_runs WHERE owner=? AND created<? "
                    "AND status IN ('completed','stopped','failed')",
                    (OWNER, time.time() - 86400 * base.limits.retention_days),
                )
                base._rotate_completed(owner=OWNER)
                db.execute(
                    "INSERT INTO language_runs VALUES (?,?,?,?,?,?,?)",
                    (
                        state["id"],
                        OWNER,
                        key,
                        state["created"],
                        state["status"],
                        json.dumps(state["config"]),
                        text,
                    ),
                )
            else:
                db.execute(
                    "UPDATE language_runs SET status=?,state=? WHERE id=? AND owner=?",
                    (state["status"], text, state["id"], OWNER),
                )

    def fail_last(self, rid: str, code: str) -> None:
        base = self.base
        base._access(OWNER, SAVE_OPERATION)
        with base._lock, base._transaction(SAVE_OPERATION, reclaim=True):
            state = self.get(rid)
            state.update(status="failed", error=code)
            base._connection().execute(
                "UPDATE language_runs SET status=?,state=? WHERE id=? AND owner=?",
                ("failed", _json(state, base.limits.run_bytes), rid, OWNER),
            )

    def delete(self, rid: str) -> None:
        with self.base._lock, self.base._transaction("language.delete", reclaim=True):
            if self.get(rid)["status"] in {"running", "stopping"}:
                raise LabError("runtime_busy")
            self.base._connection().execute(
                "DELETE FROM language_runs WHERE owner=? AND id=?", (OWNER, rid)
            )
