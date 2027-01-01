"""Synthetic contract fixtures for the W6 offline accounting CLI."""

import csv
import io
import json

import pytest

from venom_module_cooperation_lab.perception import voyager_distributed as w6


def encoded(value):
    return json.dumps(value).encode()


def test_projection_and_profile(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = b"fixture image"
    digest = w6.sha(data)
    (tmp_path / digest).write_bytes(data)
    corners = {"CA": [0, 10], "CB": [10, 10], "CC": [10, 0], "CD": [0, 0]}
    world = {"CA": [0, 0], "CB": [10, 0], "CC": [10, 10], "CD": [0, 10]}
    result = dict(
        status="validated",
        source_id="rider",
        frame_ref=None,
        image_sha256=digest,
        capture_id="capture",
        plane_id="cabinet",
        width=20,
        height=20,
        support_px=list(reversed(corners.values())),
        homography=[[1, 0, 0], [0, -1, 10], [0, 0, 1]],
    )
    profile = dict(
        status="validated",
        revision=1,
        session_id="session",
        results=[result],
        cabinet_flush_confirmed=False,
        geometry=dict(
            unit="cm",
            anchor={"status": "unmeasured"},
            planes={"cabinet": {"points": world}},
        ),
    )
    capture = dict(
        id="capture",
        confirmed=True,
        image_sha256=digest,
        points=corners,
        source_id="rider",
        plane_id="cabinet",
        width=20,
        height=20,
        frame_ref=None,
    )
    state = dict(profiles={"p": profile}, sessions={"session": {"captures": [capture]}})
    report = w6.profile_report(encoded(state), "p", tmp_path)
    assert report["results"][0]["max_corner_fit_cm"] == pytest.approx(0)
    assert report["world_relocalization"] == "BLOCKED"
    assert report["results"][0]["exact_frame_ref"] is False
    result["frame_ref"] = dict(sha256=digest, source_id="rider", width=20, height=20)
    capture["frame_ref"] = result["frame_ref"].copy()
    assert w6.profile_report(encoded(state), "p", tmp_path)["results"][0][
        "exact_frame_ref"
    ]
    result["frame_ref"]["width"] = 21
    with pytest.raises(ValueError, match="frame mismatch"):
        w6.profile_report(encoded(state), "p", tmp_path)
    result["frame_ref"] = None
    capture["frame_ref"] = None
    for field, value in (
        ("source_id", "xiaomi"),
        ("plane_id", "floor"),
        ("width", 21),
        ("cabinet_region", "right_door"),
    ):
        previous = capture.get(field)
        capture[field] = value
        with pytest.raises(ValueError, match="capture metadata mismatch"):
            w6.profile_report(encoded(state), "p", tmp_path)
        capture[field] = previous
    capture["confirmed"] = False
    with pytest.raises(ValueError, match="unconfirmed"):
        w6.profile_report(encoded(state), "p", tmp_path)
    capture["confirmed"] = True
    profile["geometry"]["unit"] = "m"
    with pytest.raises(ValueError, match="centimetre"):
        w6.profile_report(encoded(state), "p", tmp_path)
    profile["geometry"]["unit"] = "cm"
    result["support_px"] = [[21, 21]] * 4
    with pytest.raises(ValueError, match="local support"):
        w6.profile_report(encoded(state), "p", tmp_path)
    result["support_px"] = [[1, 1]] * 4
    with pytest.raises(ValueError, match="landmarks outside"):
        w6.profile_report(encoded(state), "p", tmp_path)
    (tmp_path / digest).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="image mismatch"):
        w6.profile_report(encoded(state), "p", tmp_path)
    with pytest.raises(ValueError, match="denominator"):
        w6.project([[1, 0, 0], [0, 1, 0], [0, 0, 0]], [1, 1])
    with pytest.raises(ValueError, match="dimensions"):
        w6.project([[1]], [1, 1])


def pair_fixture(root):
    condition = "daylight_offline"
    folder = root / "voyager_camera_samples" / w6.CONDITIONS[condition]
    window = "window_01"
    manifest = dict(
        frames={"rider": [], "xiaomi": []}, pairs=[], exposure_clock_verified=False
    )
    observations = []
    entries = []
    for i in range(30):
        entry = dict(
            condition=condition,
            window=window,
            slot=i,
            partition="diagnostic_dev_only",
            host_receipt_delta_ms=1.0,
        )
        details = dict(host_receipt_delta_ms=1.0)
        for source, size in (("rider", 2), ("xiaomi", 5)):
            path = f"{window}/{source}/{i}.jpg"
            content = bytes([i]) * size
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_bytes(content)
            digest = w6.sha(content)
            manifest["frames"][source].append(
                dict(file=path, sha256=digest, bytes=size)
            )
            details[source] = entry[source] = path
            entry[source + "_sha"] = digest
        manifest["pairs"].append(details)
        entries.append(entry)
        signal = dict(contains_person=True, elapsed_ms=1.0)
        observations.append(
            encoded(
                dict(
                    condition=condition,
                    window=window,
                    slot=i,
                    partition="diagnostic_dev_only",
                    rider=signal,
                    xiaomi=signal,
                )
            )
        )
    (folder / window / "manifest.json").write_bytes(encoded(manifest))
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(entries[0]))
    writer.writeheader()
    writer.writerows(entries)
    return b"\n".join(observations), buffer.getvalue().encode()


def test_pair_cost_and_no_unmatched_third(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    views, pairs = pair_fixture(tmp_path)
    report = w6.paired_report(views, pairs, tmp_path, set())
    assert report["pairs"] == 30
    assert report["exact_calibrated_archive_images"] == 0
    costs = {
        (row["cycle"], row["policy"]): row["encoded_bytes"] for row in report["costs"]
    }
    assert costs[(2, "pair")] == 105
    assert costs[(2, "rider")] == 60
    assert costs[(2, "xiaomi")] == 150
    assert costs[(6, "pair")] == 35
    assert report["third_source"].startswith("BLOCKED")
    with pytest.raises(ValueError, match="incomplete"):
        w6.paired_report(views, b"\n".join(pairs.splitlines()[:-1]), tmp_path, set())
    with pytest.raises(ValueError, match="non-DEV"):
        w6.paired_report(
            views, pairs.replace(b"diagnostic_dev_only", b"test"), tmp_path, set()
        )
    with pytest.raises(ValueError, match="delta mismatch"):
        w6.paired_report(views, pairs.replace(b",1.0,", b",2.0,"), tmp_path, set())
    with pytest.raises(ValueError, match="duplicate"):
        w6.paired_report(views + b"\n" + views, pairs, tmp_path, set())
    manifest_path = next(tmp_path.rglob("manifest.json"))
    manifest = json.loads(manifest_path.read_bytes())
    for delta in (-1.0, float("inf")):
        for entry in manifest["pairs"]:
            entry["host_receipt_delta_ms"] = delta
        manifest_path.write_bytes(encoded(manifest))
        malformed = pairs.replace(b",1.0,", f",{delta},".encode())
        with pytest.raises(ValueError, match="delta mismatch"):
            w6.paired_report(views, malformed, tmp_path, set())
    manifest["exposure_clock_verified"] = True
    manifest_path.write_bytes(encoded(manifest))
    with pytest.raises(ValueError, match="exposure clock"):
        w6.paired_report(views, pairs, tmp_path, set())


def test_k0_single_pair_third_are_coverage_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    refs = []
    samples = []
    for name in ("xiaomi", "rider", "loona"):
        data = name.encode()
        path = tmp_path / (name + ".jpg")
        path.write_bytes(data)
        samples.append(
            dict(
                file=path.name,
                bytes=len(data),
                sha256=w6.sha(data),
                width=20,
                height=20,
            )
        )
        refs.append(
            dict(
                source_id=name,
                stream="rgb",
                plane_id="cabinet",
                archive_file=path.name,
                source_manifest="manifest.json",
                width=20,
                height=20,
                points={"CA": [0, 0]},
            )
        )
    (tmp_path / "manifest.json").write_bytes(encoded(dict(samples=samples)))
    data = encoded(dict(status="archive_proposals_only", references=refs))
    report = w6.k0_report(data, tmp_path)
    assert len(report["results"]) == 7
    assert report["results"][-1]["manual_landmark_union"] == 1
    assert report["matched_spacetime_episode"] is False
    assert report["results"][-1]["encoded_bytes"] == 16
    (tmp_path / "rider.jpg").write_bytes(b"changed")
    with pytest.raises(ValueError, match="image mismatch"):
        w6.k0_report(data, tmp_path)


def test_prior_evidence_and_cli(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    motion = encoded(w6.benchmark(2))
    paired = dict(input_sha256={"views": "digest"}, previous_views={"2": {}})
    temporal = encoded(
        dict(
            status="BLOCKED",
            qualification="M09 unchanged",
            input_sha256={
                "views/dev.jsonl": "digest",
                "motion/dev.json": w6.sha(motion),
            },
            views_real_dev_proxy={"2": {}},
            capture_count=1,
            sequences={"one": {}},
        )
    )
    assert w6.prior_report(temporal, motion, paired)["motion_synthetic_scenes"] == 2
    with pytest.raises(ValueError, match="prior replay mismatch"):
        w6.prior_report(temporal.replace(b"BLOCKED", b"PASS"), motion, paired)
    monkeypatch.setattr(w6, "profile_report", lambda *_: {"results": []})
    monkeypatch.setattr(w6, "paired_report", lambda *_: paired)
    monkeypatch.setattr(w6, "k0_report", lambda *_: {})
    paths = {
        "temporal": temporal,
        "motion": motion,
        "views": b"",
        "pairs": b"",
        "calibration": b"",
        "k0": b"",
    }
    argv = [
        "--archive-root",
        str(tmp_path),
        "--profile-id",
        "profile",
        "--output",
        "result.json",
    ]
    for arg, content in paths.items():
        (tmp_path / arg).write_bytes(content)
        argv.extend(["--" + arg, arg])
    assert w6.main(argv) == 0
    assert (
        json.loads((tmp_path / "result.json").read_bytes())["qualification"]
        == "BLOCKED"
    )
    assert w6.main(argv) == 2  # protect the existing report
