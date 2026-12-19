import hashlib

import pytest

from venom_module_cooperation_lab.language import (
    datasets,
    research_cli,
    snapshots,
    turing,
)


def test_r7_projection(tmp_path, capsys):
    row = dict(
        source="local",
        run="abc",
        created=1.0,
        dimension="rules",
        metric="r3_rules",
        protocol="test",
        units=1,
        tokens=None,
        cost_usd=None,
        total=1,
        planned=1,
        value=1,
        raw="private",
        common=[
            dict(peer=name, value=1, total=1, other=0, speaker="private")
            for name in ("b", "a")
        ],
    )
    card = dict(
        model="a",
        revision=None,
        configuration="x",
        backend="y",
        user="private",
        evidence=[row],
    )
    data = dict(profiles=[card, dict(card, model="b")], skipped=1)
    bundle = snapshots.freeze(data)
    row["common"].reverse()
    data["profiles"].reverse()
    assert snapshots.freeze(data) == bundle
    assert b"private" not in snapshots.encode(bundle)
    path = tmp_path / "input.json"
    path.write_bytes(snapshots.encode(bundle))
    args = ["--root", str(tmp_path)]
    for _ in range(2):
        research_cli.main([*args, "save", str(path)])
        assert capsys.readouterr().out.strip() == bundle["manifest"]["version"]
    assert len(list((tmp_path / "datasets").glob("*.r7"))) == 1
    research_cli.main([*args, "report", bundle["manifest"]["version"]])
    assert capsys.readouterr().out.encode() == snapshots.markdown(bundle)
    bundle["manifest"]["revision"] = "changed"
    with pytest.raises(ValueError, match="invalid_snapshot"):
        snapshots.save(tmp_path, bundle)
    with pytest.raises(ValueError, match="file_too_large"):
        research_cli.limited(path, 1, tmp_path)
    link = tmp_path / "alias"
    link.symlink_to(path)
    with pytest.raises(OSError):
        research_cli.limited(link, 1, tmp_path)
    outside = tmp_path / ".." / "outside"
    with pytest.raises(ValueError, match="invalid_input_path"):
        research_cli.limited(outside, 1, tmp_path)
    nested = tmp_path / "nested"
    nested.mkdir()
    sample = nested / "data"
    sample.write_bytes(b"ok")
    assert research_cli.limited(sample, 2, tmp_path) == b"ok"


def test_r7_r4_index(tmp_path, monkeypatch, capsys):
    args = ["--root", str(tmp_path)]
    with pytest.raises(SystemExit):
        research_cli.main([*args, "index-r4"])
    data = b'[[["private"],["dialogue"]]]'
    (tmp_path / turing.FILE).write_bytes(data)
    monkeypatch.setattr(turing, "SHA", hashlib.sha256(data).hexdigest())
    research_cli.main([*args, "index-r4"])
    m, rows = datasets.read_dataset(tmp_path / "datasets", "convai-r4-index", "v1")
    assert [r["label"] for r in rows] == ["H", "M"]
    assert m["adapted"]
    assert b"private" not in snapshots.encode(rows)
    assert capsys.readouterr().out.strip() == m["sha256"]
    manifest = tmp_path / "manifest"
    manifest.write_bytes(snapshots.encode(m))
    payload = tmp_path / "data"
    payload.write_bytes(snapshots.lines(rows))
    research_cli.main([*args, "import", str(manifest), str(payload)])
    assert capsys.readouterr().out.strip() == m["sha256"]
    payload.write_bytes(b"{}")
    with pytest.raises(SystemExit):
        research_cli.main([*args, "import", str(manifest), str(payload)])
