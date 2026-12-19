"""R7 reports need no live stores or model calls."""

import pytest

from venom_module_cooperation_lab.language.archive_report import render

DIGEST = "3a" * 32


def test_empty_archive_and_invalid_checksum():
    empty = dict(profiles=[], skipped=2)
    report = render(empty, DIGEST)
    assert "Brak pomiarów" in report
    assert "**2**" in report
    with pytest.raises(ValueError, match="invalid_dataset_digest"):
        render(empty, "unknown")


def test_report_aggregate_only_and_deterministic():
    base = dict(
        source="local",
        run="run-1",
        protocol="research-r4-convai-v1",
        value=0,
        total=2,
        planned=2,
        units=2,
        metric="r4_single",
        tokens=123,
        cost_usd=0.00000012,
        sensitivity=[0, 0],
        participant_id="SECRET",
        text="SECRET",
        common=[dict(peer="SECRET")],
    )
    other = dict(base, metric="r4_pair", value=None, total=0, sensitivity=None)
    receipts = dict(
        base,
        metric="w1_receipts",
        value=1,
        protocol="sal-w1/legacy",
        run="run-2",
        sensitivity=None,
        cost_usd=None,
        tokens=None,
    )
    p = dict(
        model="model`\n## Test|<img>",
        revision=None,
        backend="ollama",
        configuration="settings",
        evidence=[base, other, receipts],
        prompt="SECRET",
    )
    data = dict(profiles=[p], skipped=0)
    report = render(data, DIGEST)
    assert report == render(data, DIGEST)
    assert DIGEST in report
    assert "SECRET" not in report
    assert "<img>" not in report
    assert "\n## Test" not in report
    assert "adaptacja" in report
    assert "ConvAI 2017" in report
    assert "0/2 | 2/2 | 2 | 0.0% – 0.0%" in report
    assert "— | 0/2" in report
    assert "1/2 | 1/2" in report
    assert "niepełnym pokryciem **2**" in report
    assert report.count("run-1") == 1
    assert report.count("0.00000012") == 2
    assert "0.00000024" not in report
