"""Synthetic DEV benchmark for track and whole-frame observation budgets."""

import argparse
import json
import math
import random
from collections import defaultdict
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from statistics import fmean

from ..language.research_cli import write_new_report

SEED = 31122026
WIDTH = 4
TRACKS = WIDTH * WIDTH
POLICIES = ("none", "random_tracks", "tracks", "random_frame", "frame")


@dataclass(frozen=True)
class History:
    position: complex
    velocity: complex
    lag: float

    def predict(self, horizon: float) -> complex:
        return self.position + self.velocity * (horizon + self.lag)


def select(policy: str, scores: list[float], seed: int) -> tuple[int, ...]:
    """Rank using only divergence of forecasts available at decision time."""
    if policy == "none":
        return ()
    rng = random.Random(seed)
    if policy == "random_tracks":
        return tuple(rng.sample(range(TRACKS), WIDTH))
    if policy == "tracks":
        return tuple(
            sorted(range(TRACKS), key=scores.__getitem__, reverse=True)[:WIDTH]
        )
    if policy == "random_frame":
        start = WIDTH * rng.randrange(WIDTH)
    elif policy == "frame":
        start = max(range(0, TRACKS, WIDTH), key=lambda k: sum(scores[k : k + WIDTH]))
    else:
        raise ValueError("unknown policy")
    return tuple(range(start, start + WIDTH))


def _position(kind: int, v: complex, t: float) -> complex:
    s = min(t, 1)
    w = math.pi / 2
    return (
        v
        * (
            0,
            t,
            0,
            -t,
            1j * t,
            s - s * s / 2,
            t + t * t / 4,
            complex(math.sin(w * t), 1 - math.cos(w * t)) / w,
        )[kind]
    )


def _scene(seed: int) -> tuple[list[History], list[tuple[int, complex]]]:
    rng = random.Random(seed)
    kinds = list(range(8)) * 2
    rng.shuffle(kinds)
    histories = []
    truth = []
    for kind in kinds:
        angle = rng.uniform(0, math.tau)
        v = (
            rng.uniform(2, 6) * complex(math.cos(angle), math.sin(angle))
            if kind
            else 0j
        )
        lag = rng.choice((0.0, 0.5, 1.0))
        sigma = rng.choice((0.0, 0.15))
        prev, last = (
            -v * age + complex(rng.gauss(0, sigma), rng.gauss(0, sigma))
            for age in (lag + 0.5, lag)
        )
        histories.append(History(last, (last - prev) * 2, lag))
        truth.append((kind, v))
    return histories, truth


def visibility(mode: str, seed: int) -> list[bool]:
    if mode == "clear":
        return [True] * TRACKS
    group = {"shared": WIDTH, "independent": 1}[mode]
    rng = random.Random(seed)
    return [ok for _ in range(TRACKS // group) for ok in [rng.random() < 0.5] * group]


def _p95(values: list[float]) -> float:
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


@dataclass(frozen=True)
class Trial:
    errors: list[float]
    confirmations: int
    views: int


def _metrics(trials: list[Trial]) -> dict[str, float]:
    errors = [e for trial in trials for e in trial.errors]
    return {
        "mean_error": fmean(errors),
        "p95_error": _p95(errors),
        "p95_scene_mean_error": _p95([fmean(t.errors) for t in trials]),
        "confirmations": sum(t.confirmations for t in trials),
        "empty_scenes": sum(t.confirmations == 0 for t in trials),
        "mean_views": fmean(t.views for t in trials),
        "p95_views": _p95([float(t.views) for t in trials]),
    }


def benchmark(scenes: int = 96) -> dict[str, object]:
    if not 1 <= scenes <= 512:
        raise ValueError("expected 1..512 scenes")
    rows = []
    for horizon in (0.5, 1.0, 2.0):
        groups: dict[tuple[str, str, float, str], list[Trial]] = defaultdict(list)
        for i in range(scenes):
            history, truth = _scene(SEED + i)
            hold = [z.position for z in history]
            cv = [z.predict(horizon) for z in history]
            scores = [abs(a - b) for a, b in zip(hold, cv, strict=True)]
            plans = {p: select(p, scores, SEED + 1000 + i) for p in POLICIES}
            target = [_position(k, v, horizon) for k, v in truth]
            for mode, delay in product(("clear", "independent", "shared"), (0.0, 0.5)):
                visible = visibility(mode, SEED + 2000 + i)
                delayed = [_position(k, v, horizon - delay) for k, v in truth]
                for policy, chosen in plans.items():
                    seen = {j for j in chosen if visible[j]}
                    views = len({j // WIDTH for j in chosen})
                    for base, forecast in (("hold", hold), ("cv", cv)):
                        # Forecasts never enter the confirmed history.
                        errors = [
                            abs(y - (delayed[j] if j in seen else forecast[j]))
                            for j, y in enumerate(target)
                        ]
                        groups[base, mode, delay, policy].append(
                            Trial(errors, len(seen), views)
                        )
        for (base, mode, delay, policy), trials in groups.items():
            rows.append(
                dict(
                    horizon_s=horizon,
                    base=base,
                    visibility=mode,
                    delay_s=delay,
                    policy=policy,
                    track_slots=0 if policy == "none" else WIDTH,
                    **_metrics(trials),
                )
            )
    return {
        "split": "synthetic_dev",
        "seed": SEED,
        "scenes": scenes,
        "tracks_per_scene": TRACKS,
        "tracks_per_view": WIDTH,
        "rows": rows,
    }


def main(args: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scenes", type=int, default=96)
    options = parser.parse_args(args)
    report = benchmark(options.scenes)
    write_new_report(
        options.output, json.dumps(report, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    main()
