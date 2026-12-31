import json
from pathlib import Path

import pytest

from venom_module_cooperation_lab.perception import voyager_motion as motion


def test_frame_optimizes_sum_under_one_view():
    scores: list[float] = [8, 0, 0, 0, 3, 3, 3, 3, 7, 0, 0, 0, 6, 0, 0, 0]
    assert motion.select("frame", scores, 1) == (4, 5, 6, 7)
    assert motion.select("tracks", scores, 1) == (0, 8, 12, 4)
    for policy in motion.POLICIES[1:]:
        assert len(set(motion.select(policy, scores, 1))) == 4
    with pytest.raises(ValueError):
        motion.select("oracle", scores, 1)


def test_shared_visibility_and_history():
    ok = motion.visibility("shared", 42)
    assert ok == [False] * 4 + [True] * 12
    assert ok != motion.visibility("independent", 42)
    history = motion.History(1j, 2j, 0.5)
    assert history.predict(1.0) == 4j
    assert history.predict(0.5) == 3j
    assert history == motion.History(1j, 2j, 0.5)


def test_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(tmp_path)
    args = ["--output", "report.json", "--scenes", "24"]
    motion.main(args)
    with pytest.raises(FileExistsError):
        motion.main(args)
    report = json.loads(Path("report.json").read_text())
    assert report == motion.benchmark(24)
    assert report["split"] == "synthetic_dev"
    rows = report["rows"]
    assert len(rows) == 180
    for row in rows:
        views = row["p95_views"]
        if row["policy"] == "none":
            assert views == row["confirmations"] == row["track_slots"] == 0
            assert row["empty_scenes"] == 24
        else:
            assert row["track_slots"] == 4
            if row["policy"].endswith("frame"):
                assert views == 1
                if row["visibility"] == "shared":
                    assert 0 < row["empty_scenes"] < 24
                    assert row["confirmations"] == 4 * (24 - row["empty_scenes"])
            else:
                assert 1 < views <= 4
            if row["visibility"] == "clear":
                assert row["confirmations"] == 96
    cv = {
        (r["policy"], r["delay_s"]): r["mean_error"]
        for r in rows
        if r["base"] == "cv" and r["visibility"] == "clear" and r["horizon_s"] == 1
    }
    assert cv["none", 0] == cv["none", 0.5]
    assert cv["frame", 0] < cv["frame", 0.5]
    assert cv["tracks", 0] < cv["none", 0]


def test_bounds_and_nearest_rank():
    assert motion._p95(list(map(float, range(1, 21)))) == 19
    for count in (0, 513):
        with pytest.raises(ValueError):
            motion.benchmark(count)
