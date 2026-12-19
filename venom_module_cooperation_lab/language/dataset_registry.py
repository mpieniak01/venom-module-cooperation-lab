"""Read-only inventory. Generic imports never expose their rows to HTTP clients."""

from pathlib import Path
from typing import Any

from ..errors import LabError
from . import datasets, snapshots

Row = dict[str, Any]
MAX_VERSIONS = 100
MAX_BYTES = 2 * datasets.MAX_DATA
_INVALID = (OSError, ValueError, LookupError, TypeError, RecursionError, OverflowError)


def _directory(root: Path) -> Path:
    directory = root / "datasets"
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise LabError("dataset_storage_unavailable", 409)
    return directory


def _metadata(path: Path, created: float) -> Row:
    name, version = path.stem.split("@", 1)
    manifest, rows = datasets.read_dataset(path.parent, name, version)
    downloadable = name == snapshots.NAME
    if downloadable:
        profiles = snapshots.restore({"manifest": manifest, "records": rows})
        count = len(profiles["profiles"])
    else:
        count = len(rows)
    selected = {
        key: manifest[key]
        for key in (
            "name",
            "version",
            "sha256",
            "language",
            "split",
            "license",
            "adapted",
        )
    }
    snapshots.encode(selected)
    return dict(selected, created=created, records=count, downloadable=downloadable)


def inventory(root: Path) -> Row:
    directory = _directory(root)
    if not directory.exists():
        return {"items": [], "skipped": 0}
    candidates = []
    skipped = 0
    for path in directory.iterdir():
        if path.suffix != ".r7":
            continue
        try:
            info = path.lstat()
            candidates.append((info.st_mtime, path, info.st_size))
        except OSError:
            skipped += 1
    items = []
    remaining = MAX_BYTES
    for index, (created, path, size) in enumerate(sorted(candidates, reverse=True)):
        if index >= MAX_VERSIONS or size > remaining:
            skipped += 1
            continue
        remaining -= size
        try:
            items.append(_metadata(path, created))
        except _INVALID:
            skipped += 1
    return {"items": items, "skipped": skipped}


def verified(root: Path, version: str) -> Row:
    try:
        bundle = snapshots.load(_directory(root), version)
        snapshots.restore(bundle)
        return bundle
    except FileNotFoundError as exc:
        raise LabError("dataset_not_found", 404) from exc
    except _INVALID as exc:
        raise LabError("dataset_integrity_error", 409) from exc
