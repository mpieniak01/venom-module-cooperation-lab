"""Local-only import and reproducible archive reporting."""

import argparse
import sys
from pathlib import Path

from . import datasets, snapshots


def limited(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("file_too_large")
    return data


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
            m = datasets.parse_manifest(limited(a.manifest, datasets.MAX_MANIFEST))
            datasets.import_dataset(root, m, limited(a.jsonl, datasets.MAX_DATA))
            print(m["sha256"])
        elif a.action == "save":
            bundle = datasets.parse_object(
                limited(a.bundle, datasets.MAX_DATA + datasets.MAX_MANIFEST)
            )
            print(snapshots.save(root, bundle))
        else:
            sys.stdout.buffer.write(snapshots.markdown(snapshots.load(root, a.version)))
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        parser.error(f"Invalid dataset or storage error ({type(exc).__name__})")


if __name__ == "__main__":
    main()
