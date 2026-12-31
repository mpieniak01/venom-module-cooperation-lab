import json

import pytest

from venom_module_cooperation_lab.perception.voyager_views import compare, main


def sample(i, **kwargs):
    return (
        dict(
            partition="diagnostic_dev_only",
            condition="daylight_offline",
            window="window_01",
            slot=i,
            rider=dict(contains_person=i == 0, elapsed_ms=1),
            xiaomi=dict(contains_person=i == 1, elapsed_ms=2),
        )
        | kwargs
    )


def encode(*rows):
    return b"\n".join(json.dumps(row).encode() for row in rows)


def test_equal_cost_and_no_lookahead():
    data = encode(*(sample(i, human_label=i == 1) for i in reversed(range(5))))
    report = compare(data, 4, 4)
    assert report["excluded_tail_pairs"] == 1
    rider, xiaomi, pair = report["conditions"]["daylight_offline"]["results"]
    assert [r["calls"] for r in (rider, xiaomi, pair)] == [2, 2, 2]
    assert [r["historical_ms_sum"] for r in (rider, xiaomi, pair)] == [2, 4, 3]
    assert rider["counts"]["human_label"] == dict(tp=1, tn=2, fp=1, fn=0)
    assert xiaomi["counts"]["proxy_or"]["fn"] == 2
    assert pair["counts"]["proxy_and"]["fp"] == 4
    assert pair["counts"]["proxy_or"] == dict(tp=2, tn=0, fp=2, fn=0)
    assert pair["mean_age_slots"] == 1.5


@pytest.mark.parametrize(
    "data",
    [
        b"",
        encode(sample(0)),
        encode(sample(0), sample(0)),
        encode(sample(0), sample(2)),
        encode(sample(0, human_label=True), sample(1)),
        encode(sample(0, partition="test"), sample(1)),
        encode(sample(0, xiaomi=None), sample(1)),
        encode(sample(0, rider={"contains_person": "1", "elapsed_ms": 1}), sample(1)),
    ],
)
def test_bad_stream(data):
    with pytest.raises(ValueError):
        compare(data, 2, 2)


@pytest.mark.parametrize("slots,cycle", [(0, 2), (4, 0), (6, 3), (5, 4)])
def test_bad_budget(slots, cycle):
    with pytest.raises(ValueError):
        compare(encode(sample(0), sample(1)), slots, cycle)


def test_cli(tmp_path):
    source = tmp_path / "dev.jsonl"
    output = tmp_path / "report.json"
    source.write_bytes(
        encode(
            *(
                sample(i, condition=c)
                for c in ("daylight_offline", "dusk_offline")
                for i in range(2)
            )
        )
    )
    args = [
        "--root",
        str(tmp_path),
        "--input",
        str(source),
        "--output",
        str(output),
        "--slots",
        "2",
        "--cycle",
        "2",
    ]
    assert main(args) == 0
    report = json.loads(output.read_text())
    assert not report["human_labels"]
    assert len(report["conditions"]) == 2
    for condition in report["conditions"].values():
        assert condition["results"][2]["counts"]["proxy_or"]["tp"] == 2
    assert main(args) == 2
