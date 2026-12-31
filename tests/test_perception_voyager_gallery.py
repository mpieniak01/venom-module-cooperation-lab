"""Paired I09 gallery, synthetic DEV only."""

import hashlib
import json

import pytest

from venom_module_cooperation_lab.perception import representation_study as study
from venom_module_cooperation_lab.perception import voyager_gallery as gallery


def _lines(rows):
    return "".join(json.dumps(row) + "\n" for row in rows).encode()


def example():
    red, blue, green = "ff0000", "0000ff", "00ff00"
    mask = dict(width=3, height=1, pixels=[0, 1])
    views = [
        dict(
            origin_id=str(i) * 64,
            session_id="gallery",
            instance_id=identity,
            mask=mask,
            rgb_hex=color * 2 + f"{i:06x}",
        )
        for i, (identity, color) in enumerate(
            [("r", red), ("r", "fa0101"), ("b", blue), ("b", "0101fe")]
        )
    ]
    stream = dict(session_id="query", epoch="one", pipeline_revision="dev")
    plan = dict(
        version=1,
        partition="dev",
        dev_sessions=["query", "gallery"],
        reserved_sessions=["sealed"],
        segformer_v21="a" * 64,
        instance="b" * 64,
        minimum=0.5,
        margin=0.1,
        views=views,
    )
    rows: dict[str, list[dict]] = dict(trials=[], queries=[], labels=[], baselines=[])
    for i, colors in enumerate(
        [red * 2, blue * 2, red + blue, green * 2, red * 2, red * 2, red * 2]
    ):
        key = dict(episode_id=f"ep{i}", origin_id=str(i + 4).zfill(64))
        rows["trials"].append(
            dict(
                mode="export",
                cancelled_ms=None,
                request=dict(
                    episode_id=key["episode_id"],
                    streams={"rider": stream},
                    lost_ms=10,
                    deadline_ms=20,
                ),
                rider=[dict(**key, **stream, source="rider", received_ms=15)],
            )
        )
        auto = (
            None if i == 4 else dict(width=3, height=1, pixels=[2]) if i == 6 else mask
        )
        rows["queries"].append(
            dict(
                **key,
                version=1,
                rgb_hex=colors + ("0000ff" if i == 6 else f"{100 + i:06x}"),
                detected_mask=auto,
                tracked=i not in (4, 5),
                verified_mask=mask,
            )
        )
        rows["labels"].append(
            dict(
                **key,
                version=1,
                instance_id="r",
                verified_mask=mask,
                conditions=[("similar", "dusk", "occlusion")[i % 3]],
            )
        )
        control = dict(tracked=True, instance_id=None, latency_ms=1, peak_bytes=100)
        for arm in ("segformer_v21", "instance"):
            rows["baselines"].append(
                dict(
                    **key,
                    version=1,
                    variant=arm,
                    profile_sha256=plan[arm],
                    gallery_origins=[v["origin_id"] for v in views],
                    detected_mask=mask,
                    automatic=control,
                    verified=control,
                    verified_mask_sha256=study.Mask.model_validate(mask).digest(),
                )
            )
    return plan, rows


def files(plan, rows):
    data = {name: _lines(items) for name, items in rows.items()}
    plan.update(
        {
            name + "_sha256": hashlib.sha256(raw).hexdigest()
            for name, raw in data.items()
        }
    )
    return {"plan": json.dumps(plan).encode(), **data}


def test_paired_cli(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name, data in files(*example()).items():
        (tmp_path / name).write_bytes(data)
    args = (
        "--plan plan --trials trials --queries queries "
        "--baselines baselines --outputs out --manifest freeze"
    ).split()
    assert gallery.main(args) == 0
    assert gallery.main(args) == 2
    assert (
        study.main(
            (
                "--manifest freeze --trials trials --labels labels "
                "--outputs out --output result"
            ).split()
        )
        == 0
    )
    scores = json.loads((tmp_path / "result").read_text())["scores"]["multiview"]["all"]
    auto = scores["automatic"]
    assert [
        auto[k]
        for k in ("correct", "wrong", "miss", "lost_track", "refusal", "coverage")
    ] == [1, 2, 1, 1, 2, 3 / 7]
    assert scores["verified"]["correct"] == 4
    assert scores["verified"]["wrong"] == 1


@pytest.mark.parametrize(
    "change",
    [
        lambda p, r: p.update(partition="test"),
        lambda p, r: p.update(reserved_sessions=["gallery"]),
        lambda p, r: p["views"][0].update(session_id="query"),
        lambda p, r: p["views"][0].update(origin_id=r["queries"][0]["origin_id"]),
        lambda p, r: p["views"].append(p["views"][0]),
        lambda p, r: p["views"].pop(),
        lambda p, r: r["queries"][0].update(rgb_hex=p["views"][0]["rgb_hex"]),
        lambda p, r: r["queries"][0].update(rgb_hex="010203"),
        lambda p, r: r["queries"][0].update(instance_id="r"),
        lambda p, r: r["queries"][0].update(detected_mask=None),
        lambda p, r: r["queries"][0].update(
            detected_mask=dict(width=5, height=1, pixels=[1])
        ),
        lambda p, r: r["queries"].append(r["queries"][0]),
        lambda p, r: r["baselines"].pop(),
        lambda p, r: r["baselines"][0].update(profile_sha256="e" * 64),
    ],
)
def test_bad_input(change):
    plan, rows = example()
    change(plan, rows)
    data = files(plan, rows)
    with pytest.raises(ValueError):
        gallery.generate(
            gallery.Plan.model_validate_json(data["plan"]),
            data["trials"],
            data["queries"],
            data["baselines"],
        )


def test_second_view_and_margin():
    data = files(*example())
    plan = gallery.Plan.model_validate_json(data["plan"])
    ref = gallery._enroll(plan, set())
    query = ref["r"][0]
    assert gallery._identify(plan, ref, query) == "r"
    ref["r"][1] = ref["b"][0]
    assert gallery._identify(plan, ref, query) == "r"
    assert (
        gallery._identify(plan.model_copy(update={"minimum": 0.51}), ref, query) is None
    )
    assert (
        gallery._identify(
            plan,
            ref,
            [0.51 * x + 0.49 * y for x, y in zip(query, ref["b"][0], strict=True)],
        )
        is None
    )


def test_margin_roundoff_preserves_boundary_and_rejects_ties():
    plan = gallery.Plan.model_validate_json(files(*example())["plan"])
    views = {"r": [[1.0, 0.0, 0.0]], "b": [[0.6, 0.0, 0.4]]}
    assert gallery._identify(plan, views, [0.7, 0.3, 0.0]) == "r"
    assert gallery._identify(plan, views, [0.699999, 0.300001, 0.0]) is None
    tiny = plan.model_copy(update={"margin": 1e-17})
    assert gallery._identify(tiny, views, [0.6, 0.4, 0.0]) is None


def test_oversized_manifest_leaves_no_outputs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    plan, rows = example()
    plan["reserved_sessions"] = [str(i).zfill(64) for i in range(18000)]
    for name, data in files(plan, rows).items():
        (tmp_path / name).write_bytes(data)
    args = (
        "--plan plan --trials trials --queries queries "
        "--baselines baselines --outputs out --manifest freeze"
    )
    assert gallery.main(args.split()) == 2
    assert not (tmp_path / "out").exists()
    assert not (tmp_path / "freeze").exists()
