"""Offline R6 game evidence."""

import time

import pytest

from venom_module_cooperation_lab.evaluation.store import EvaluationStore
from venom_module_cooperation_lab.language.profile_games import OWNER, collect

MODEL = dict(model_id="test", provider="ollama", digest="d", quantization="q4")


@pytest.mark.asyncio
async def test_live_preserves_versions_and_counts_one_opening(rig):
    store = rig[0].store
    assert collect(store) == ([], 0)
    for version in ("v1", "v2", "broken"):
        cfg = dict(
            scenario_id="tic_tac_toe",
            scenario_version=version,
            game_count=2,
            model=MODEL,
            prompts=["SENSITIVE"],
        )
        store.create_run(version, cfg, owner=OWNER, idempotency_key=version)
        store.append_event(
            version, "usage", dict(input_tokens=2, output_tokens=3), owner=OWNER
        )
        for number in [1, 1, 2]:
            store.append_event(
                version,
                "game",
                dict(
                    series={"number": number},
                    finished=number == 1,
                    strategy=dict(
                        mode="test",
                        model_moves=4,
                        worse_moves=5 if version == "broken" else 1,
                    ),
                ),
                owner=OWNER,
            )
        store.set_run_status(version, "failed", owner=OWNER)
    profiles, skipped = collect(store)
    assert skipped == 1
    assert len(profiles) == 2
    assert profiles[0]["configuration"] != profiles[1]["configuration"]
    assert "SENSITIVE" not in repr(profiles)
    done, moves = profiles[0]["evidence"]
    assert (done["value"], done["total"], done["planned"], done["units"]) == (
        1,
        2,
        2,
        1,
    )
    assert (moves["value"], moves["total"], moves["tokens"]) == (3, 4, 5)


@pytest.mark.asyncio
async def test_evaluations_missing_self_play_and_skipped(rig):
    store = rig[0].store
    for name in ("model", "optimal", "unknown"):
        cfg = dict(
            protocol="old" if name == "unknown" else "game-eval-v2",
            observation_mode="history_replay",
            episode_memory="fresh",
            opponent=name,
            model_identity=MODEL,
        )
        episode = dict(
            case_id="a", game="nim", status="invalid_format", started_at=1, decisions=[]
        )
        EvaluationStore(store).create(
            dict(
                id=name,
                key=name,
                created=time.time(),
                status="completed",
                config=cfg,
                episodes=[episode, dict(episode, status="skipped", started_at=None)],
            )
        )
    profiles, skipped = collect(store)
    assert skipped == 1
    assert len(profiles) == 2
    done, success = next(p["evidence"] for p in profiles if len(p["evidence"]) == 2)
    assert (done["value"], done["total"], done["planned"]) == (0, 1, 2)
    assert success["value"] is None
    assert success["total"] == 0
    assert success["tokens"] is None
