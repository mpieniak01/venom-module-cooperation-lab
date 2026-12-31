"""Generate the multiview arm of a frozen I09 DEV comparison from masked RGB."""

import argparse
import hashlib
import json
import math
import resource
import sys
from collections import defaultdict
from pathlib import Path
from time import perf_counter_ns
from typing import Annotated, Literal

from pydantic import Field

from ..language.research_cli import limited, write_new_report
from . import V1, Id, Record
from .geometry_study import Digest, _load_rows, _verify_digest
from .representation_study import (
    MANIFEST_MAX_BYTES,
    Decision,
    Manifest,
    Mask,
    Output,
    index_trials,
)

Histogram = list[float]
Gallery = dict[str, list[Histogram]]
RGB = Annotated[str, Field(pattern=r"^(?:[0-9a-f]{6})+$", max_length=24_000_000)]


class View(Record):
    origin_id: Digest
    session_id: Id
    instance_id: Id
    mask: Mask
    rgb_hex: RGB


class Query(V1):
    episode_id: Id
    origin_id: Digest
    rgb_hex: RGB
    detected_mask: Mask | None
    tracked: bool
    verified_mask: Mask


class Plan(V1):
    partition: Literal["dev"]
    dev_sessions: list[Id]
    reserved_sessions: list[Id]
    trials_sha256: Digest
    labels_sha256: Digest
    baselines_sha256: Digest
    queries_sha256: Digest
    segformer_v21: Digest
    instance: Digest
    minimum: float = Field(gt=0, le=1)
    margin: float = Field(gt=0, le=1)
    views: list[View] = Field(max_length=256)

    def freeze(self) -> Manifest:
        profile = self.model_dump(include={"minimum", "margin", "views"})
        profile["algorithm"] = "rgb444-intersection-mean-v1"
        digest = hashlib.sha256(json.dumps(profile, sort_keys=True).encode())
        return Manifest(
            version=1,
            partition=self.partition,
            trials_sha256=self.trials_sha256,
            labels_sha256=self.labels_sha256,
            outputs_sha256=self.baselines_sha256,
            profiles={
                "segformer_v21": self.segformer_v21,
                "instance": self.instance,
                "multiview": digest.hexdigest(),
            },
            dev_sessions=self.dev_sessions,
            reserved_sessions=self.reserved_sessions,
            gallery={v.origin_id: v.session_id for v in self.views},
        )


def _image(rgb_hex: str, mask: Mask, seen: set[bytes]) -> bytes:
    if len(rgb_hex) != 6 * mask.width * mask.height:
        raise ValueError("RGB dimensions differ from mask")
    data = bytes.fromhex(rgb_hex)
    digest = hashlib.sha256(data).digest()
    if digest in seen:
        raise ValueError("repeated image content")
    seen.add(digest)
    return data


def _histogram(rgb: bytes, mask: Mask) -> Histogram:
    bins = [0] * 4096
    for p in mask.pixels:
        r, g, b = rgb[3 * p : 3 * p + 3]
        bins[(r >> 4) * 256 + (g >> 4) * 16 + (b >> 4)] += 1
    return [count / len(mask.pixels) for count in bins]


def _enroll(plan: Plan, seen: set[bytes]) -> Gallery:
    gallery: Gallery = defaultdict(list)
    for view in plan.views:
        rgb = _image(view.rgb_hex, view.mask, seen)
        gallery[view.instance_id].append(_histogram(rgb, view.mask))
    if len(gallery) < 2 or any(len(views) < 2 for views in gallery.values()):
        raise ValueError("need competing identities and multiple views per ID")
    return gallery


def _identify(plan: Plan, gallery: Gallery, query: Histogram) -> str | None:
    scores = []
    for identity, views in gallery.items():
        total = sum(sum(map(min, query, view)) for view in views)
        scores.append((total / len(views), identity))
    scores.sort(reverse=True)
    best, winner = scores[0]
    gap = best - scores[1][0]
    if (
        best < plan.minimum
        or gap <= 0
        or (
            gap < plan.margin
            and not math.isclose(gap, plan.margin, rel_tol=0, abs_tol=1e-15)
        )
    ):
        return None
    return winner


def _decide(
    plan: Plan, gallery: Gallery, rgb: bytes, mask: Mask | None, tracked: bool
) -> Decision:
    start = perf_counter_ns()
    identity = None
    if tracked and mask is not None:
        identity = _identify(plan, gallery, _histogram(rgb, mask))
    return Decision(
        tracked=tracked,
        instance_id=identity,
        latency_ms=(perf_counter_ns() - start) / 1e6,
        peak_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
    )


def _predict(
    plan: Plan, manifest: Manifest, gallery: Gallery, query: Query, seen: set[bytes]
) -> Output:
    mask = query.detected_mask
    verified = query.verified_mask
    if mask is None and query.tracked:
        raise ValueError("track without detection")
    if mask and (mask.width, mask.height) != (verified.width, verified.height):
        raise ValueError("mask shape mismatch")
    rgb = _image(query.rgb_hex, verified, seen)
    return Output(
        version=1,
        episode_id=query.episode_id,
        origin_id=query.origin_id,
        variant="multiview",
        profile_sha256=manifest.profiles["multiview"],
        gallery_origins=list(manifest.gallery),
        detected_mask=mask,
        automatic=_decide(plan, gallery, rgb, mask, query.tracked),
        verified_mask_sha256=verified.digest(),
        verified=_decide(plan, gallery, rgb, verified, True),
    )


def generate(
    plan: Plan, trials: bytes, queries: bytes, baselines: bytes
) -> tuple[Manifest, str]:
    """Pair predictions without opening the truth file or accessing query ID labels."""
    _verify_digest(trials, plan.trials_sha256)
    _verify_digest(queries, plan.queries_sha256)
    _verify_digest(baselines, plan.baselines_sha256)
    freeze = plan.freeze()
    if len(freeze.gallery) != len(plan.views):
        raise ValueError("duplicate view origin")
    pending = index_trials(freeze, trials)
    if len(pending) * len(plan.views) > 100_000:
        raise ValueError("split this study into smaller DEV campaigns")
    seen: set[bytes] = set()
    gallery = _enroll(plan, seen)
    outputs = []
    expected = {}
    for q in _load_rows(queries, Query):
        if q.origin_id not in pending.pop(q.episode_id, set()):
            raise ValueError("unexpected query")
        prediction = _predict(plan, freeze, gallery, q, seen)
        outputs.append(prediction)
        for arm in ("segformer_v21", "instance"):
            expected[q.episode_id, arm] = prediction
    for o in _load_rows(baselines, Output):
        target = expected.pop((o.episode_id, o.variant), None)
        if (
            target is None
            or o.origin_id != target.origin_id
            or o.verified_mask_sha256 != target.verified_mask_sha256
            or o.profile_sha256 != freeze.profiles[o.variant]
            or not set(o.gallery_origins) <= freeze.gallery.keys()
            or (o.detected_mask is None and o.automatic.tracked)
            or any(
                d.instance_id is not None and (not d.tracked or not o.gallery_origins)
                for d in (o.automatic, o.verified)
            )
        ):
            raise ValueError("unpaired baseline")
        outputs.append(o)
    if pending or expected:
        raise ValueError("incomplete DEV evidence")
    data = "".join(o.model_dump_json() + "\n" for o in outputs)
    if len(data.encode()) > 64 * 1024**2:
        raise ValueError("outputs exceed I09 limit")
    return freeze.model_copy(
        update={"outputs_sha256": hashlib.sha256(data.encode()).hexdigest()}
    ), data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "trials", "queries", "baselines", "outputs", "manifest"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--root", type=Path)
    args = parser.parse_args(argv)
    try:
        plan = Plan.model_validate_json(limited(args.plan, 64 * 1024**2, args.root))
        manifest, data = generate(
            plan,
            limited(args.trials, 32 * 1024**2, args.root),
            limited(args.queries, 64 * 1024**2, args.root),
            limited(args.baselines, 64 * 1024**2, args.root),
        )
        serialized = manifest.model_dump_json() + "\n"
        if len(serialized.encode()) > MANIFEST_MAX_BYTES:
            raise ValueError("manifest exceeds I09 limit")
        write_new_report(args.outputs, data, args.root)
        write_new_report(args.manifest, serialized, args.root)
    except (OSError, ValueError, RecursionError):
        print("Invalid DEV gallery or unavailable output path", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
