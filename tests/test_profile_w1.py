"""W1 profile only uses immutable grades and recorded costs."""

import json
import sqlite3
from contextlib import closing
from unittest.mock import Mock

import pytest

from venom_module_cooperation_lab.language import profile_w1 as w1
from venom_module_cooperation_lab.language.evidence import versions

PROMPT = w1.fingerprint("private")
BASE = dict(
    versions=versions(), instructions={PROMPT: "private"}, parameters={"temperature": 0}
)
STEP = dict(case="c", model="m", variant="json", role="B1")
RECEIPT = dict(
    text="private",
    prompt_sha256=PROMPT,
    original={"passed": False},
    input_tokens=3,
    output_tokens=2,
)


def test_collect(tmp_path, monkeypatch):
    store = Mock(root=tmp_path)
    archive = Mock()
    monkeypatch.setattr(w1, "LanguageStore", lambda _: archive)
    archive.history.return_value = [
        dict(config={"w2_seed": 1}),
        dict(config={}, id="x", created=1),
    ]
    archive.get.return_value = dict(
        **BASE,
        protocol="sal-w1",
        identities={"m": {"revision": "r", "artifact": "m"}},
        steps=[
            dict(STEP, id="a"),
            dict(STEP, id="b", role="B2"),
            dict(STEP, id="c", role="A"),
        ],
        results={"a": RECEIPT},
    )
    folder = tmp_path / "language-remote" / "remote"
    folder.mkdir(parents=True)
    (folder.parent / "bad").symlink_to(folder)
    plan = dict(
        **BASE,
        providers={"m": "provider"},
        rows=[dict(STEP, key="a", prompt_sha256=PROMPT)],
    )
    with closing(sqlite3.connect(folder / "receipts.sqlite")) as db, db:
        db.executescript(
            "create table plan(data); create table calls(id,result);"
            "create table instructions(digest,content);"
        )
        db.execute("insert into plan values (?)", (json.dumps(plan),))
        db.execute("insert into instructions values (?,?)", (PROMPT, "private"))
        db.execute(
            "insert into calls values (?,?)",
            (
                "a",
                json.dumps(
                    dict(RECEIPT, usage={"total_tokens": 12}, cost_usd="0.00001")
                ),
            ),
        )
    profiles, skipped = w1.collect(store)
    assert skipped == 1
    assert len(profiles) == 2
    assert "private" not in str(profiles)
    local, remote = profiles
    assert local["revision"] == "r"
    assert remote["revision"] is None
    read, task, receipts = local["evidence"]
    assert read["tokens"] == 5
    assert read["value"] == 0
    assert read["total"] == 1
    assert task["value"] is None
    assert task["planned"] == 1
    assert receipts["metric"] == "w1_receipts"
    row = remote["evidence"][0]
    assert row["tokens"] == 12
    assert row["cost_usd"] == 0.00001
    assert row["_samples"] == read["_samples"]
    assert row["_samples"]


def test_legacy_and_invalid():
    plan = dict(
        parameters={},
        providers={"m": "provider"},
        rows=[dict(STEP, key="a"), dict(STEP, key="b")],
    )
    profiles = w1._profiles(plan, {"a": {"text": "private"}}, "run", 0, local=False)
    row = profiles[0]["evidence"][0]
    assert row["metric"] == "w1_receipts"
    assert row["value"] == 1
    assert row["total"] == 2
    assert row["tokens"] is row["cost_usd"] is None
    with pytest.raises(ValueError, match="unknown"):
        w1._profiles(plan, {"other": {}}, "run", 0, local=False)
    plan["rows"] = [dict(STEP, key="a", prompt_sha256=PROMPT)]
    plan.update(BASE)
    for result in [{"text": "private"}, dict(RECEIPT, original={"passed": None})]:
        with pytest.raises(ValueError, match="invalid"):
            w1._profiles(plan, {"a": result}, "run", 0, local=False)
    plan["rows"] *= 2
    with pytest.raises(ValueError, match="duplicate"):
        w1._profiles(plan, {}, "run", 0, local=False)
