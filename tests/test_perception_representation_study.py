import hashlib
import json
from pathlib import Path

import pytest

from venom_module_cooperation_lab.perception import representation_study as study


def evidence():
    stream = dict(session_id="query", epoch="1", pipeline_revision="2")
    trials = []
    labels = []
    outputs = []
    profiles = {v: str(i) * 64 for i, v in enumerate(study.VARIANTS)}
    for i in range(5):
        common = dict(episode_id=f"ep{i}", origin_id=str(i + 3) * 64)
        trials.append(
            dict(
                mode="export",
                cancelled_ms=None,
                rider=[],
                request=dict(
                    episode_id=common["episode_id"],
                    streams={"loona": stream},
                    lost_ms=10,
                    deadline_ms=20,
                ),
                loona=[dict(**common, **stream, source="loona", received_ms=15)],
            )
        )
        mask = study.Mask(width=2, height=2, pixels=[0, 1])
        labels.append(
            dict(
                version=1,
                **common,
                instance_id="id",
                verified_mask=mask.model_dump(),
                conditions=["similar"] if i == 0 else ["occlusion"],
            )
        )
        for v in study.VARIANTS:
            outputs.append(
                dict(
                    version=1,
                    **common,
                    variant=v,
                    profile_sha256=profiles[v],
                    gallery_origins=["a" * 64, "b" * 64],
                    detected_mask=dict(width=2, height=2, pixels=[1, 2]) if i else None,
                    automatic=dict(
                        tracked=i >= 2,
                        instance_id=[None, None, None, "other", "id"][i],
                        latency_ms=i,
                        peak_bytes=100 + i,
                    ),
                    verified_mask_sha256=mask.digest(),
                    verified=dict(
                        tracked=True, instance_id="id", latency_ms=1, peak_bytes=20
                    ),
                )
            )
    return (
        dict(
            version=1,
            partition="dev",
            profiles=profiles,
            dev_sessions=["query", "ref"],
            reserved_sessions=["holdout"],
            gallery={"a" * 64: "ref", "b" * 64: "ref"},
        ),
        trials,
        labels,
        outputs,
    )


def serialize(m, trials, labels, outputs):
    files = {}
    for key, rows in zip(
        ("trials", "labels", "outputs"), (trials, labels, outputs), strict=True
    ):
        files[key] = "\n".join(map(json.dumps, rows)).encode()
        m[key + "_sha256"] = hashlib.sha256(files[key]).hexdigest()
    files["manifest"] = json.dumps(m).encode()
    return files


def test_paired_cli(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = ["--output", "report"]
    for key, data in serialize(*evidence()).items():
        Path(key).write_bytes(data)
        args.extend(["--" + key, key])
    assert study.main(args) == 0
    report = Path("report").read_text()
    assert "ep0" not in report
    assert study.main(args) == 2
    for result in json.loads(report)["scores"].values():
        auto = result["all"]["automatic"]
        assert auto == dict(
            miss=1,
            lost_track=1,
            refusal=1,
            wrong=1,
            correct=1,
            n=5,
            detection_rate=0.8,
            coverage=0.4,
            p95_ms=4,
            peak_bytes=104,
            detected_mean_iou=1 / 3,
        )
        assert result["all"]["verified"]["correct"] == 5
        assert result["similar"]["automatic"]["coverage"] == 0
        assert result["dusk"]["automatic"]["coverage"] is None


@pytest.mark.parametrize(
    "change",
    [
        lambda m, t, labels, o: m.update(partition="test"),
        lambda m, t, labels, o: m.update(reserved_sessions=["query"]),
        lambda m, t, labels, o: t.clear(),
        lambda m, t, labels, o: t[0].update(mode="synthetic"),
        lambda m, t, labels, o: t[0].update(cancelled_ms=15),
        lambda m, t, labels, o: t.append(t[0]),
        lambda m, t, labels, o: labels[0].update(origin_id="c" * 64),
        lambda m, t, labels, o: labels[0]["verified_mask"].update(pixels=[4]),
        lambda m, t, labels, o: o.pop(),
        lambda m, t, labels, o: o.append(o[0]),
        lambda m, t, labels, o: o[0].update(gallery_origins=[]),
        lambda m, t, labels, o: o[2].update(gallery_origins=["a" * 64] * 2),
        lambda m, t, labels, o: o[0]["automatic"].update(tracked=True),
        lambda m, t, labels, o: o[3]["detected_mask"].update(width=3),
        lambda m, t, labels, o: o[1].update(verified_mask_sha256="b" * 64),
    ],
)
def test_bad_freeze(change):
    rows = evidence()
    change(*rows)
    f = serialize(*rows)
    with pytest.raises(ValueError):
        study.evaluate(
            study.Manifest.model_validate_json(f["manifest"]),
            f["trials"],
            f["labels"],
            f["outputs"],
        )


def test_empty_gallery_only_for_abstentions():
    m, trials, labels, outputs = evidence()
    row = outputs[-2]
    row["gallery_origins"] = []
    row["verified"]["instance_id"] = None

    def run():
        f = serialize(m, trials, labels, outputs)
        return study.evaluate(
            study.Manifest.model_validate_json(f["manifest"]),
            f["trials"],
            f["labels"],
            f["outputs"],
        )

    with pytest.raises(ValueError, match="gallery evidence"):
        run()
    row["automatic"]["instance_id"] = None
    outputs[0]["gallery_origins"] = []
    outputs[0]["verified"]["instance_id"] = None
    assert run()["scores"]["instance"]["all"]["automatic"]["refusal"] == 2
