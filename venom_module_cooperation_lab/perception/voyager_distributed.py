"""Offline W6 evidence and transfer accounting for archived camera observations."""

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import defaultdict
from itertools import combinations
from pathlib import Path
from typing import Any

from ..language.research_cli import limited, write_new_report
from .voyager_motion import benchmark
from .voyager_views import Pair, compare

MAX_BYTES = 16 * 1024**2
CONDITIONS = {
    "daylight_offline": "20261228T135448+0100_natural_light",
    "dusk_offline": "20261228T153617+0100_current_low_light_check",
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def project(matrix: list[list[float]], point: list[float]) -> list[float]:
    if len(matrix) != 3 or any(len(row) != 3 for row in matrix) or len(point) != 2:
        raise ValueError("invalid projection dimensions")
    xyz = [
        sum(a * b for a, b in zip(row, [*point, 1.0], strict=True)) for row in matrix
    ]
    if not all(map(math.isfinite, xyz)) or abs(xyz[2]) < 1e-8:
        raise ValueError("invalid projection denominator")
    return [xyz[0] / xyz[2], xyz[1] / xyz[2]]


def profile_report(state: bytes, profile_id: str, image_root: Path) -> dict[str, Any]:
    stored = json.loads(state)
    profile = stored["profiles"][profile_id]
    captures = {
        capture["id"]: capture
        for capture in stored["sessions"][profile["session_id"]]["captures"]
    }
    geometry = profile["geometry"]
    if geometry["unit"] != "cm" or profile["status"] != "validated":
        raise ValueError("expected validated centimetre profile")
    results = []
    for row in profile["results"]:
        if row["status"] != "validated":
            continue
        digest = row["image_sha256"]
        if len(digest) != 64 or sha(limited(image_root / digest, MAX_BYTES)) != digest:
            raise ValueError("calibrated image mismatch")
        reference = row["frame_ref"]
        if reference is not None and (
            reference["sha256"] != digest
            or reference["source_id"] != row["source_id"]
            or reference["width"] != row["width"]
            or reference["height"] != row["height"]
        ):
            raise ValueError("calibrated frame mismatch")
        region = row.get("cabinet_region") or row["plane_id"]
        plane = geometry["planes"][row["plane_id"]]
        if row.get("cabinet_region"):
            plane = plane[region]
        expected = plane["points"]
        capture = captures[row["capture_id"]]
        if not capture["confirmed"] or capture["image_sha256"] != digest:
            raise ValueError("unconfirmed calibration capture")
        if any(
            capture.get(field) != row.get(field)
            for field in (
                "source_id",
                "plane_id",
                "cabinet_region",
                "width",
                "height",
                "frame_ref",
            )
        ):
            raise ValueError("calibrated capture metadata mismatch")
        support = row["support_px"]
        if len(support) != 4 or any(
            not (0 <= x < row["width"] and 0 <= y < row["height"]) for x, y in support
        ):
            raise ValueError("invalid local support")
        points = [project(row["homography"], point) for point in support]
        # Cabinet support is top-first while landmark labels start at the bottom.
        # Compare named corners on the same captured image.
        marked = capture["points"]
        if len(expected) != 4 or any(
            not any(math.dist(marked[name], vertex) < 0.001 for vertex in support)
            for name in expected
        ):
            raise ValueError("calibrated landmarks outside support")
        residual = max(
            math.dist(project(row["homography"], marked[name]), xy)
            for name, xy in expected.items()
        )
        results.append(
            dict(
                source=row["source_id"],
                region=region,
                capture_sha256=digest,
                width=row["width"],
                height=row["height"],
                exact_frame_ref=reference is not None,
                support_cm=points,
                support_bounds_cm=[
                    [min(axis), max(axis)] for axis in zip(*points, strict=True)
                ],
                max_corner_fit_cm=residual,
                natural_error_cm=row.get("natural_error_cm"),
                plane_pose=row.get("plane_pose", {}).get("status"),
                qualified_scope="exact_image_planar_support_only",
            )
        )
    return dict(
        profile_id=profile_id,
        revision=profile["revision"],
        input_sha256=sha(state),
        unit="cm",
        results=results,
        anchor_status=geometry["anchor"]["status"],
        cabinet_flush_confirmed=profile["cabinet_flush_confirmed"],
        world_relocalization="BLOCKED",
        cross_view_transform="BLOCKED",
    )


def image_sample(
    root: Path, source: str, manifest: dict, file: str, digest: str
) -> int:
    candidates = [row for row in manifest["frames"][source] if row["file"] == file]
    if len(candidates) != 1 or candidates[0]["sha256"] != digest:
        raise ValueError("pair archive binding mismatch")
    content = limited(root / file, MAX_BYTES)
    if sha(content) != digest or len(content) != candidates[0]["bytes"]:
        raise ValueError("pair archived image mismatch")
    return len(content)


def paired_report(
    views: bytes, pairs: bytes, archive_root: Path, calibrated: set[str]
) -> dict[str, Any]:
    observations: dict[tuple[str, str, int], Pair] = {}
    for line in views.splitlines():
        row = Pair.model_validate_json(line)
        key: tuple[str, str, int] = (row.condition, row.window, row.slot)
        if key in observations:
            raise ValueError("duplicate view slot")
        observations[key] = row
    totals: dict[tuple[str, int, str], list[int]] = defaultdict(list)
    manifests: dict[tuple[str, str], dict] = {}
    seen = set()
    exact = 0
    deltas: dict[str, list[float]] = defaultdict(list)
    for entry in csv.DictReader(pairs.decode().splitlines()):
        condition, window, slot = (
            entry["condition"],
            entry["window"],
            int(entry["slot"]),
        )
        key = (condition, window, slot)
        if (
            entry["partition"] != "diagnostic_dev_only"
            or key not in observations
            or key in seen
        ):
            raise ValueError("unmatched or non-DEV pair")
        seen.add(key)
        root = archive_root / "voyager_camera_samples" / CONDITIONS[condition]
        if (condition, window) not in manifests:
            manifests[condition, window] = json.loads(
                limited(root / window / "manifest.json", MAX_BYTES)
            )
        manifest = manifests[condition, window]
        matches = [
            p
            for p in manifest["pairs"]
            if p["rider"] == entry["rider"] and p["xiaomi"] == entry["xiaomi"]
        ]
        if len(matches) != 1 or manifest["exposure_clock_verified"]:
            raise ValueError("expected unverified exposure clock pair")
        delta = float(entry["host_receipt_delta_ms"])
        if (
            not math.isfinite(delta)
            or delta < 0
            or not math.isclose(
                delta, matches[0]["host_receipt_delta_ms"], abs_tol=1e-6
            )
        ):
            raise ValueError("receipt delta mismatch")
        deltas[condition].append(delta)
        costs = {}
        for source in ("rider", "xiaomi"):
            digest = entry[f"{source}_sha"]
            costs[source] = image_sample(root, source, manifest, entry[source], digest)
            exact += digest in calibrated
        if slot < 30:
            for cycle in (2, 6, 10):
                for source in ("rider", "xiaomi"):
                    if slot % (cycle // 2) == 0:
                        totals[condition, cycle, source].append(costs[source])
                if slot % cycle == 0:
                    totals[condition, cycle, "pair"].extend(costs.values())
    if seen != set(observations):
        raise ValueError("incomplete view/pair join")
    return dict(
        pairs=len(seen),
        exact_calibrated_archive_images=exact,
        transfer_unit="encoded_image_bytes",
        costs=[
            dict(condition=c, cycle=n, policy=p, calls=len(v), encoded_bytes=sum(v))
            for (c, n, p), v in sorted(totals.items())
        ],
        host_receipt_delta_max_ms={c: max(v) for c, v in deltas.items()},
        previous_views={str(c): compare(views, 30, c) for c in (2, 6, 10)},
        third_source="BLOCKED_no_matched_third_capture_or_decision",
        qualification="BLOCKED",
        input_sha256={"views": sha(views), "pairs": sha(pairs)},
    )


def k0_report(data: bytes, root: Path) -> dict[str, Any]:
    manifest = json.loads(data)
    if manifest["status"] != "archive_proposals_only":
        raise ValueError("expected K0 archival proposals")
    captures = {}
    for ref in manifest["references"]:
        source = json.loads(limited(root / ref["source_manifest"], MAX_BYTES))
        filename = Path(ref["archive_file"]).name
        sample = next(row for row in source["samples"] if row["file"] == filename)
        content = limited(root / ref["archive_file"], MAX_BYTES)
        if (
            sha(content) != sample["sha256"]
            or len(content) != sample["bytes"]
            or (sample["width"], sample["height"]) != (ref["width"], ref["height"])
        ):
            raise ValueError("K0 image mismatch")
        if (
            ref["plane_id"] == "cabinet"
            and ref["stream"] == "rgb"
            and ref["source_id"] in ("xiaomi", "rider", "loona")
        ):
            if ref["source_id"] in captures:
                raise ValueError("duplicate K0 cabinet source")
            captures[ref["source_id"]] = (set(ref["points"]), len(content))
    results = []
    for size in range(1, len(captures) + 1):
        for names in combinations(sorted(captures), size):
            points = [captures[name][0] for name in names]
            results.append(
                dict(
                    sources=names,
                    manual_landmark_union=len(set.union(*points)),
                    manual_landmark_intersection=len(set.intersection(*points)),
                    encoded_bytes=sum(captures[name][1] for name in names),
                )
            )
    return dict(
        status="historical_archive_proposals_only",
        unit="pixel",
        input_sha256=sha(data),
        matched_spacetime_episode=False,
        results=results,
        qualification="BLOCKED",
    )


def prior_report(
    temporal: bytes, motion: bytes, paired: dict[str, Any]
) -> dict[str, Any]:
    prior = json.loads(temporal)
    synthetic = json.loads(motion)
    if (
        prior["status"] != "BLOCKED"
        or prior["qualification"] != "M09 unchanged"
        or prior["input_sha256"]["views/dev.jsonl"] != paired["input_sha256"]["views"]
        or prior["input_sha256"]["motion/dev.json"] != sha(motion)
        or prior["views_real_dev_proxy"] != paired["previous_views"]
        or synthetic["split"] != "synthetic_dev"
        or synthetic != benchmark(synthetic["scenes"])
    ):
        raise ValueError("prior replay mismatch")
    return dict(
        input_sha256={"temporal": sha(temporal), "motion": sha(motion)},
        capture_count=prior["capture_count"],
        sequences=len(prior["sequences"]),
        motion_synthetic_scenes=synthetic["scenes"],
        motion_synthetic_rows=len(synthetic["rows"]),
        matched_spacetime_episode=False,
        qualification="BLOCKED",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "views",
        "pairs",
        "calibration",
        "k0",
        "archive-root",
        "output",
        "temporal",
        "motion",
    ):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--profile-id", required=True)
    args = parser.parse_args(argv)
    try:
        profile = profile_report(
            limited(args.calibration, MAX_BYTES),
            args.profile_id,
            args.calibration.parent / "images",
        )
        pair = paired_report(
            limited(args.views, MAX_BYTES),
            limited(args.pairs, MAX_BYTES),
            args.archive_root,
            {r["capture_sha256"] for r in profile["results"]},
        )
        k0 = k0_report(limited(args.k0, MAX_BYTES), args.archive_root)
        prior = prior_report(
            limited(args.temporal, MAX_BYTES), limited(args.motion, MAX_BYTES), pair
        )
        report = dict(
            qualification="BLOCKED",
            calibration=profile,
            paired=pair,
            k0=k0,
            prior=prior,
        )
        write_new_report(
            args.output, json.dumps(report, indent=2, allow_nan=False) + "\n"
        )
    except (ValueError, KeyError, TypeError, OSError, StopIteration, RecursionError):
        print("Invalid W6 DEV archive or output", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
