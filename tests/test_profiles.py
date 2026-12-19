"""R6 comparisons use only archived data and common prompts."""

import json

import pytest

from venom_module_cooperation_lab.language import channel, laws, profiles, turing
from venom_module_cooperation_lab.language import pilot_quote as pilot


def test_local_grouping():
    for version, metric in [
        (channel.V1, "w2_pair"),
        (laws.PROTOCOL, "r3_rules"),
        (turing.PROTOCOL, "r4_single"),
    ]:
        step = dict(
            model="m",
            variant="single",
            case="x",
            id="id",
            turns="1",
            language="en",
            channel="pair",
        )
        if version != channel.V1:
            step["protocol"] = version
        receipt = dict(
            error=None,
            input_tokens=7,
            output_tokens=1,
            prompt_sha256="hash",
            original=dict(passed=True, checks={"schema": True}),
        )
        run = dict(
            protocol=version,
            versions=channel.versions(version),
            steps=[step],
            parameters={},
            identities={"m": dict(artifact="name", provider="local")},
            results={"id": receipt},
            created=1,
            id="run",
            status="completed",
        )
        row = profiles.local(run)[0]["evidence"][0]
        assert row["metric"] == metric
        assert row["value"] == 1
        assert row["tokens"] == 8
        step["protocol"] = "wrong"
        with pytest.raises(ValueError, match="mixed_protocol"):
            profiles.local(run)
        run["versions"] = {}
        with pytest.raises(ValueError, match="unrecognized"):
            profiles.local(run)
    assert profiles._group(dict(protocol=channel.V1, channel="empty")) is None
    assert (
        profiles._outcome("r4_pair", dict(error=None, original={"checks": {}}), set())
        is None
    )


def test_comparison_is_paired_and_versioned():
    def card(name, rev, version, obs):
        row = dict(
            **profiles._measure(obs),
            run="run",
            created=1,
            protocol="p",
            metric="m",
            _scope=version,
        )
        return dict(
            model=name,
            revision=rev,
            backend="local",
            configuration="cfg",
            evidence=[row],
        )

    obs = [
        ("a", "key", True),
        ("a", "repeat", False),
        ("b", "other", True),
        ("c", "missing", None),
    ]
    a = card("A", "1", "v1", obs)
    b = card("B", "2", "v1", [("a", "key", False)])
    c = card("B", "3", "v2", obs)
    merged = profiles.merge([a, b, c])
    assert len(merged) == 3
    row = merged[0]["evidence"][0]
    assert row["sensitivity"] == [0.5, 1.0]
    assert row["units"] == 2
    assert row["total"] == 3
    assert row["planned"] == 4
    (matched,) = row["common"]
    assert matched["total"] == matched["value"] == 1
    assert not matched["other"]
    assert "common" not in merged[2]["evidence"][0]
    assert "_samples" not in json.dumps(merged)


@pytest.mark.asyncio
async def test_archive(rig, monkeypatch):
    store = rig[0].store
    assert profiles.collect(store) == dict(profiles=[], skipped=0)
    model = pilot.MODELS[0]
    entries = []
    for i, step in enumerate(pilot._steps(model, False)):
        data = json.loads(pilot.l2._keys(pilot.SEED)[i // 2])
        answer = (
            [[row[k] for k in ("id", "city", "next", "units")] for row in data]
            if i < 2
            else pilot.l2._answer(data)
        )
        receipt = dict(
            model=model,
            provider="offline",
            receipt_id=pilot._digest(["r2b-v1", model, step.ticket])[:32],
            text=json.dumps(answer),
            usage=dict(total_tokens=5),
            cost_usd="0.001",
        )
        entries.append(
            dict(
                receipt=receipt,
                prompt=step.user,
                plan="hash",
                ticket=step.ticket,
                seed=pilot.SEED,
                created=123,
            )
        )
    monkeypatch.setattr(
        profiles.pilot_run, "_archive", lambda store, m: entries if m == model else []
    )
    result = profiles.collect(store)
    assert len(result["profiles"]) == 1
    assert sum(r["tokens"] for r in result["profiles"][0]["evidence"]) == 40
    entries[0]["prompt"] = "changed"
    assert profiles.collect(store)["skipped"] == 1


def test_revision_does_not_merge_distinct_weights():
    from venom_module_cooperation_lab.language.profile_identity import revision

    assert revision(dict(revision="tag", digest="one")) != revision(
        dict(revision="tag", digest="two")
    )


@pytest.mark.asyncio
async def test_profile_collection_skips_only_deleted_runs(rig, monkeypatch):
    store = rig[0].store
    rows = [dict(id="missing", status="completed", config=dict(w2_seed=1))]
    monkeypatch.setattr(profiles.LanguageStore, "history", lambda self: rows)

    def missing(self, rid):
        raise profiles.LabError("language_run_not_found", 404)

    monkeypatch.setattr(profiles.LanguageStore, "get", missing)
    assert profiles.collect(store) == dict(profiles=[], skipped=1)

    def forbidden(self, rid):
        raise profiles.LabError("permission_denied", 403)

    monkeypatch.setattr(profiles.LanguageStore, "get", forbidden)
    with pytest.raises(profiles.LabError, match="permission_denied"):
        profiles.collect(store)
