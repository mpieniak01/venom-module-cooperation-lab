"""Local-only import and reproducible archive reporting."""

import argparse
import os
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from . import datasets, snapshots


@contextmanager
def _parent_beneath(path: Path, root: Path | None) -> Iterator[tuple[int, str]]:
    """Resolve the parent within a trusted root without following child symlinks."""
    roots = [Path.cwd()]
    if root is not None:
        roots.insert(0, root.resolve())
    absolute = path.absolute()
    base = next((r for r in roots if absolute.is_relative_to(r)), None)
    if base is None or ".." in absolute.parts or absolute == base:
        raise ValueError("invalid_input_path")
    relative = absolute.relative_to(base)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(base, flags)
    try:
        for part in relative.parts[:-1]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        yield directory, relative.name
    finally:
        os.close(directory)


def limited(path: Path, limit: int, root: Path | None = None) -> bytes:
    """Open regular inputs beneath the operator's working directory or lab root."""
    with _parent_beneath(path, root) as (directory, name):
        fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("invalid_input_type")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("file_too_large")
    return data


def write_new_report(path: Path, contents: str, root: Path | None = None) -> None:
    """Create a new private report beneath the same trusted roots as input files."""
    with _parent_beneath(path, root) as (directory, name):
        fd = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(contents)


def main(args: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Lab storage root")
    commands = parser.add_subparsers(required=True, dest="action")
    commands.add_parser("index-r4")
    ingest = commands.add_parser("import")
    ingest.add_argument("manifest", type=Path)
    ingest.add_argument("jsonl", type=Path)
    commands.add_parser("save").add_argument("bundle", type=Path)
    commands.add_parser("report").add_argument("version")
    a = parser.parse_args(args)
    root = a.root / "datasets"
    try:
        if a.action == "index-r4":
            print(snapshots.register_r4(a.root)["sha256"])
        elif a.action == "import":
            m = datasets.parse_manifest(
                limited(a.manifest, datasets.MAX_MANIFEST, a.root)
            )
            datasets.import_dataset(
                root, m, limited(a.jsonl, datasets.MAX_DATA, a.root)
            )
            print(m["sha256"])
        elif a.action == "save":
            bundle = datasets.parse_object(
                limited(a.bundle, datasets.MAX_DATA + datasets.MAX_MANIFEST, a.root)
            )
            print(snapshots.save(root, bundle))
        else:
            sys.stdout.buffer.write(snapshots.markdown(snapshots.load(root, a.version)))
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        parser.error(f"Invalid dataset or storage error ({type(exc).__name__})")


if __name__ == "__main__":
    main()
