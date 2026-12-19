"""Immutable local R7 datasets, exercised without a model or network."""

import hashlib
import json

import pytest

from venom_module_cooperation_lab.language import datasets

DATA = b'{"id":"a","n":1,"answer":null}\n'


def manifest(data=DATA, **changes):
    return (
        dict(
            name="lab",
            version="v1",
            source="local",
            revision="123",
            language="pl",
            license="internal",
            split="dev",
            keys=["id", "n"],
            transformations=[],
            adapted=False,
            sha256=hashlib.sha256(data).hexdigest(),
            schema={"id": "string", "n": "integer", "answer": "number?"},
        )
        | changes
    )


def test_publish_once_and_extend(tmp_path):
    m = manifest()
    for _ in range(2):
        assert datasets.import_dataset(tmp_path, m, DATA) == m
    assert len(list(tmp_path.iterdir())) == 1
    for changes in (dict(revision="234"), dict(split="test")):
        with pytest.raises(ValueError, match="version_conflict"):
            datasets.import_dataset(tmp_path, m | changes, DATA)
    more = DATA + b'{"id":"a","n":2,"answer":0.3}'
    m2 = manifest(more, version="v2", adapted=True, transformations=["extend"])
    candidate = manifest(more)
    with pytest.raises(ValueError, match="version_conflict"):
        datasets.import_dataset(tmp_path, candidate, more)
    datasets.import_dataset(tmp_path, m2, more)
    assert datasets.read_dataset(tmp_path, "lab", "v1") == (m, [json.loads(DATA)])
    assert datasets.read_dataset(tmp_path, "lab", "v2") == (
        m2,
        [json.loads(row) for row in more.splitlines()],
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "../outside"},
        {"version": "/root"},
        {"license": " "},
        {"adapted": True},
        {"adapted": 1},
        {"transformations": "eval"},
        {"schema": {"id": "unknown"}},
        {"keys": ["n", "n"]},
        {"keys": ["missing"]},
        {"keys": ["answer"]},
        {"extra": True},
        {"sha256": "wrong"},
        {"sha256": "0" * 64},
    ],
)
def test_bad_manifest(tmp_path, changes):
    candidate = manifest(**changes)
    with pytest.raises(ValueError):
        datasets.import_dataset(tmp_path, candidate, DATA)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "row",
    [
        DATA,
        b"{}",
        b"[]",
        b"\xff",
        b"\n",
        b"{",
        b'{"id":"a","n":2}',
        b'{"id":" ","n":2,"answer":1}',
        b'{"id":"a","n":true,"answer":1}',
        b'{"id":"a","n":2,"answer":1,"x":1}',
        b'{"id":"a","n":2,"answer":1e400}',
        b'{"id":"a","n":2,"answer":NaN}',
        b'{"id":"a","id":"b","n":2,"answer":1}',
    ],
)
def test_invalid_second_row_is_atomic(tmp_path, row):
    data = DATA + row
    candidate = manifest(data)
    with pytest.raises(ValueError, match=":2"):
        datasets.import_dataset(tmp_path, candidate, data)
    assert not list(tmp_path.iterdir())


def test_size_limits(tmp_path, monkeypatch):
    candidate = manifest(b"")
    with pytest.raises(ValueError, match="size"):
        datasets.import_dataset(tmp_path, candidate, b"")
    monkeypatch.setattr(datasets, "MAX_MANIFEST", 10)
    candidate = manifest()
    with pytest.raises(ValueError, match="too_large"):
        datasets.import_dataset(tmp_path, candidate, DATA)


def test_integrity_on_read_and_reimport(tmp_path):
    datasets.import_dataset(tmp_path, manifest(), DATA)
    file = tmp_path / "lab@v1.r7"
    original = file.read_bytes()
    for part in (b"internal", DATA):
        file.write_bytes(original.replace(part, b"x"))
        candidate = manifest()
        with pytest.raises(ValueError, match="checksum"):
            datasets.import_dataset(tmp_path, candidate, DATA)
    file.write_bytes(original)
    (tmp_path / "lab@v2.r7").write_bytes(original)
    with pytest.raises(ValueError, match="identity"):
        datasets.read_dataset(tmp_path, "lab", "v2")
    (tmp_path / "lab@v3.r7").symlink_to(file)
    with pytest.raises(ValueError, match="invalid_dataset_file"):
        datasets.read_dataset(tmp_path, "lab", "v3")


def test_dataset_inventory(tmp_path, monkeypatch):
    from venom_module_cooperation_lab.errors import LabError
    from venom_module_cooperation_lab.language import dataset_registry

    root = tmp_path / "datasets"
    datasets.import_dataset(root, manifest(source="private"), DATA)
    (root / "unknown").touch()
    (root / "copy@v2.r7").symlink_to(root / "lab@v1.r7")
    result = dataset_registry.inventory(tmp_path)
    assert result["skipped"] == 1
    (item,) = result["items"]
    assert not item["downloadable"]
    assert item["records"] == 1
    assert "private" not in str(item)
    assert "answer" not in str(item)
    monkeypatch.setattr(dataset_registry, "MAX_BYTES", 0)
    assert dataset_registry.inventory(tmp_path) == {"items": [], "skipped": 2}
    child = tmp_path / "child"
    child.mkdir()
    (child / "datasets").symlink_to(root)
    with pytest.raises(LabError, match="dataset_storage_unavailable"):
        dataset_registry.inventory(child)
