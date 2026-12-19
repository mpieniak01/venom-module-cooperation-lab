"""Read-only game evidence from stored evaluations and live games."""

from collections.abc import Iterator
from typing import Any

from ..evaluation.config import digest
from ..evaluation.reports import summarize
from ..evaluation.store import EvaluationStore
from ..storage import TERMINAL, LabStore
from .profile_identity import revision

Row = dict[str, Any]
OWNER = "local_operator"


def _profile(cfg: Row, evidence: list[Row]) -> Row:
    m = cfg.get("model_identity") or cfg["model"]
    return {
        "model": m["model_id"],
        "revision": revision(m),
        "backend": m["provider"],
        "configuration": f"{m.get('quantization') or '—'} · {digest(cfg)[:16]}",
        "evidence": evidence,
    }


def _entry(
    run: Row,
    protocol: str,
    tokens: int | None,
    units: int,
    metric: str,
    value: int,
    total: int,
    planned: int,
) -> Row:
    if not 0 <= value <= total <= planned:
        raise ValueError("invalid_game_totals")
    return {
        "source": "game",
        "run": run["id"],
        "created": run["created"],
        "dimension": "games",
        "protocol": protocol,
        "tokens": tokens,
        "cost_usd": 0.0,
        "units": units,
        "metric": metric,
        "value": value if total else None,
        "total": total,
        "planned": planned,
    }


def _batch(run: Row) -> Row:
    cfg = run["config"]
    if cfg["protocol"] != "game-eval-v2" or run["status"] not in TERMINAL:
        raise ValueError("unsupported_game_archive")
    evidence = []
    for group in summarize(run)["by_game"]:
        game = group["game"]
        protocol = "/".join(
            [
                cfg["protocol"],
                game,
                cfg["opponent"],
                group["ttt_variant"],
                cfg["episode_memory"],
                cfg["observation_mode"],
            ]
        )
        tokens = None
        if (
            group["input_tokens"] is not None
            and group["output_tokens"] is not None
            and not run.get("attempt_history")
        ):
            tokens = group["input_tokens"] + group["output_tokens"]
        units = len(
            {
                e["case_id"]
                for e in run["episodes"]
                if e["game"] == game and e.get("started_at") is not None
            }
        )
        finished = group["completed_games"]
        planned = group["episodes"]
        evidence.append(
            _entry(
                run,
                protocol,
                tokens,
                units,
                "game_completed",
                finished,
                group["started_episodes"],
                planned,
            )
        )
        if cfg["opponent"] != "model":
            evidence.append(
                _entry(
                    run,
                    protocol,
                    tokens,
                    units,
                    "game_success",
                    group["successes"],
                    finished,
                    planned,
                )
            )
    return _profile(cfg, evidence)


def _game_events(store: LabStore, run: Row) -> Iterator[Row]:
    after = 0
    while after < run["last_seq"]:
        events = store.events(run["id"], owner=OWNER, after=after)
        if not events:
            raise ValueError("incomplete_game")
        yield from events
        after = events[-1]["seq"]


def _live(store: LabStore, run: Row) -> Row:
    cfg = run["config"]
    started = set()
    completed = set()
    strategy = {}
    usage = []
    for event in _game_events(store, run):
        payload = event["payload"]
        if event["kind"] == "usage":
            usage.extend([payload.get("input_tokens"), payload.get("output_tokens")])
        if event["kind"] == "game":
            number = payload.get("series", {}).get("number", 1)
            started.add(number)
            if payload["finished"]:
                completed.add(number)
            strategy = payload.get("strategy", {})
    tokens = sum(usage) if usage and None not in usage else None
    protocol = (
        "live/tic_tac_toe/"
        + cfg["scenario_version"]
        + "/"
        + strategy.get("mode", "standard")
    )
    # Same opening repeated across the entire series.
    units = int(bool(started))
    evidence = [
        _entry(
            run,
            protocol,
            tokens,
            units,
            "game_completed",
            len(completed),
            len(started),
            cfg.get("game_count", 1),
        )
    ]
    moves = strategy.get("model_moves")
    if moves:
        evidence.append(
            _entry(
                run,
                protocol,
                tokens,
                units,
                "game_optimal",
                moves - strategy["worse_moves"],
                moves,
                moves,
            )
        )
    return _profile(cfg, evidence)


def _history(store: LabStore) -> Iterator[Row]:
    after = None
    while page := store.list_runs(owner=OWNER, limit=100, after=after):
        for run in page:
            if (
                run["config"].get("scenario_id") == "tic_tac_toe"
                and run["status"] in TERMINAL
            ):
                yield run
        after = page[-1]["id"]


def collect(store: LabStore) -> tuple[list[Row], int]:
    archive = EvaluationStore(store)
    runs = archive.list()
    skipped = max(0, archive.count() - len(runs))
    result = []
    for run in runs:
        try:
            result.append(_batch(run))
        except (ValueError, TypeError, KeyError):
            skipped += 1
    for run in _history(store):
        try:
            result.append(_live(store, run))
        except (ValueError, TypeError, KeyError):
            skipped += 1
    return result, skipped
