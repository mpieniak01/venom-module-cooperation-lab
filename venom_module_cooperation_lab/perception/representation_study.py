"""I09 paired DEV scoring of frozen, offline, map-free identity outputs."""

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..language.research_cli import limited, write_new_report
from . import V1, Id, NonNegative, Record, Source
from .geometry_study import Digest, _load_rows, _verify_digest

Variant = Literal["segformer_v21", "instance", "multiview"]
Condition = Literal["similar", "occlusion", "dusk"]
VARIANTS = get_args(Variant)
Pixel = Annotated[int, Field(ge=0)]
Size = Annotated[int, Field(gt=0, le=16384)]


MANIFEST_MAX_BYTES = 1024**2


class Manifest(V1):
    partition: Literal["dev"]
    trials_sha256: Digest
    labels_sha256: Digest
    outputs_sha256: Digest
    profiles: dict[Variant, Digest]
    dev_sessions: list[Id]
    reserved_sessions: list[Id]
    gallery: dict[Digest, Id]


class Projection(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)


class Stream(Projection):
    session_id: Id
    epoch: Id
    pipeline_revision: Id


class Request(Projection):
    episode_id: Id
    streams: dict[Source, Stream]
    lost_ms: NonNegative
    deadline_ms: NonNegative


class Frame(Stream):
    source: Source
    episode_id: Id
    origin_id: Digest
    received_ms: NonNegative


class Trial(Projection):
    mode: Literal["export"]
    request: Request
    cancelled_ms: NonNegative | None
    rider: list[Frame]
    loona: list[Frame] = []
    xiaomi: list[Frame] = []


def _query_origins(trial: Trial, seen: set[str]) -> set[str]:
    r = trial.request
    origins: set[str] = set()
    for source in get_args(Source):
        for f in getattr(trial, source):
            stream = r.streams.get(source)
            if (
                stream is None
                or f.source != source
                or f.episode_id != r.episode_id
                or f.origin_id in seen
                or f.session_id != stream.session_id
                or f.epoch != stream.epoch
                or f.pipeline_revision != stream.pipeline_revision
                or not r.lost_ms <= f.received_ms <= r.deadline_ms
                or (
                    trial.cancelled_ms is not None
                    and f.received_ms >= trial.cancelled_ms
                )
            ):
                raise ValueError("invalid query provenance")
            origins.add(f.origin_id)
            seen.add(f.origin_id)
    return origins


def index_trials(m: Manifest, data: bytes) -> dict[str, set[str]]:
    sessions = set(m.dev_sessions)
    if (
        set(m.profiles) != set(VARIANTS)
        or len(set(m.profiles.values())) != 3
        or sessions.intersection(m.reserved_sessions)
        or not set(m.gallery.values()) <= sessions
        or len(m.gallery) < 2
    ):
        raise ValueError("invalid DEV freeze")
    seen = set(m.gallery)
    result: dict[str, set[str]] = {}
    for line in data.splitlines():
        trial = Trial.model_validate_json(line)
        r = trial.request
        if r.episode_id in result or any(
            stream.session_id not in sessions or stream.session_id in m.gallery.values()
            for stream in r.streams.values()
        ):
            raise ValueError("duplicate or non-independent query")
        result[r.episode_id] = _query_origins(trial, seen)
    if not result:
        raise ValueError("empty DEV")
    return result


class Mask(Record):
    width: Size
    height: Size
    pixels: Annotated[list[Pixel], Field(min_length=1)]

    @model_validator(mode="after")
    def check_pixels(self) -> "Mask":
        if (
            self.pixels != sorted(set(self.pixels))
            or self.pixels[-1] >= self.width * self.height
        ):
            raise ValueError("invalid pixel indices")
        return self

    def digest(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class Label(V1):
    episode_id: Id
    origin_id: Digest
    instance_id: Id
    verified_mask: Mask
    conditions: list[Condition]


class Decision(Record):
    tracked: bool
    instance_id: Id | None
    latency_ms: NonNegative
    peak_bytes: Annotated[int, Field(gt=0)]


class Output(V1):
    episode_id: Id
    origin_id: Digest
    variant: Variant
    profile_sha256: Digest
    gallery_origins: list[Digest]
    detected_mask: Mask | None
    automatic: Decision
    verified_mask_sha256: Digest
    verified: Decision


def validate_pair(m: Manifest, label: Label, o: Output) -> None:
    views = set(o.gallery_origins)
    if not views and any(d.instance_id is not None for d in (o.automatic, o.verified)):
        raise ValueError("identity requires gallery evidence")
    if (
        o.profile_sha256 != m.profiles[o.variant]
        or label.origin_id != o.origin_id
        or o.verified_mask_sha256 != label.verified_mask.digest()
        or not views <= m.gallery.keys()
        or (o.variant == "multiview" and len(views) < 2)
    ):
        raise ValueError("unpaired evidence")
    mask = o.detected_mask
    if mask and (mask.width, mask.height) != (
        label.verified_mask.width,
        label.verified_mask.height,
    ):
        raise ValueError("mask shape mismatch")
    if (mask is None and o.automatic.tracked) or any(
        not d.tracked and d.instance_id is not None for d in (o.automatic, o.verified)
    ):
        raise ValueError("identity requires a tracked detection")


def outcome(label: Label, decision: Decision) -> str:
    if not decision.tracked:
        return "lost_track"
    if decision.instance_id is None:
        return "refusal"
    return "correct" if label.instance_id == decision.instance_id else "wrong"


def metrics(pairs: list[tuple[Label, Output]], verified: bool) -> dict[str, object]:
    counts = dict.fromkeys(("miss", "lost_track", "wrong", "correct", "refusal"), 0)
    latencies = []
    peak = 0
    ious = []
    for label, o in pairs:
        d = o.verified if verified else o.automatic
        mask = label.verified_mask if verified else o.detected_mask
        if mask is None:
            counts["miss"] += 1
        else:
            counts[outcome(label, d)] += 1
            a, b = set(mask.pixels), set(label.verified_mask.pixels)
            ious.append(len(a & b) / len(a | b))
        latencies.append(d.latency_ms)
        peak = max(peak, d.peak_bytes)
    n = len(pairs)
    return dict(
        counts,
        n=n,
        coverage=(counts["correct"] + counts["wrong"]) / n if n else None,
        detection_rate=len(ious) / n if n and not verified else None,
        detected_mean_iou=math.fsum(ious) / len(ious)
        if ious and not verified
        else None,
        p95_ms=sorted(latencies)[math.ceil(0.95 * n) - 1] if n else None,
        peak_bytes=peak if n else None,
    )


def evaluate(
    m: Manifest, trials: bytes, truth: bytes, outputs: bytes
) -> dict[str, object]:
    _verify_digest(trials, m.trials_sha256)
    _verify_digest(truth, m.labels_sha256)
    _verify_digest(outputs, m.outputs_sha256)
    queries = index_trials(m, trials)
    labels = {}
    for label in _load_rows(truth, Label):
        if label.origin_id not in queries.pop(label.episode_id, set()):
            raise ValueError("invalid label")
        labels[label.episode_id] = label
    pending = {(e, v) for e in labels for v in VARIANTS}
    groups: dict[str, list[tuple[Label, Output]]] = {v: [] for v in VARIANTS}
    for o in _load_rows(outputs, Output):
        key = (o.episode_id, o.variant)
        if key not in pending:
            raise ValueError("unexpected prediction")
        pending.remove(key)
        label = labels[o.episode_id]
        validate_pair(m, label, o)
        groups[o.variant].append((label, o))
    if queries or pending:
        raise ValueError("incomplete comparison")
    scores: dict[str, dict[str, object]] = {}
    for variant, rows in groups.items():
        scores[variant] = {}
        for tag in ("all", *get_args(Condition)):
            subset = [
                pair for pair in rows if tag == "all" or tag in pair[0].conditions
            ]
            scores[variant][tag] = {
                "automatic": metrics(subset, False),
                "verified": metrics(subset, True),
            }
    return {
        "partition": "dev",
        "baseline_retained": "segformer_v21",
        "freeze_sha256": hashlib.sha256(m.model_dump_json().encode()).hexdigest(),
        "scores": scores,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "trials", "labels", "outputs", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--root", type=Path)
    args = parser.parse_args(argv)
    try:
        m = Manifest.model_validate_json(
            limited(args.manifest, MANIFEST_MAX_BYTES, args.root)
        )
        result = evaluate(
            m,
            limited(args.trials, 32 * 1024**2, args.root),
            limited(args.labels, 32 * 1024**2, args.root),
            limited(args.outputs, 64 * 1024**2, args.root),
        )
        write_new_report(args.output, json.dumps(result, indent=2) + "\n", args.root)
    except (OSError, ValueError, RecursionError):
        print("Invalid DEV evidence or unavailable report path", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
