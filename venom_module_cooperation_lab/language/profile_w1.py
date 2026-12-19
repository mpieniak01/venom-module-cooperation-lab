"""Read W1 receipts directly. Never grade an unversioned response retroactively."""

from collections import defaultdict
from typing import Any

from ..errors import LabError
from ..runner import OWNER
from .profile_identity import configuration, revision
from .remote import _path, _usd
from .service import fingerprint
from .store import LanguageStore, State
from .trials import _remote_archive

_METRICS = {"A": "w1_send", "B1": "w1_read", "B2": "w1_task"}
_INVALID = (LabError, OSError, ValueError, LookupError, TypeError, AttributeError)


def _metric(step: State, local: bool, graded: bool) -> str:
    if not graded or step["role"] == "H6" or (local and step["role"] == "A"):
        return "w1_receipts"
    return _METRICS[step["role"]]


def _usage(
    seen: list[tuple[State, State]], local: bool
) -> tuple[list[int | None], float | None]:
    tokens: list[int | None] = []
    cost: float | None = 0.0 if local else None
    if local:
        tokens = [r.get(k) for _, r in seen for k in ("input_tokens", "output_tokens")]
    else:
        tokens = [(r.get("usage") or {}).get("total_tokens") for _, r in seen]
        if seen and all(r.get("cost_usd") is not None for _, r in seen):
            cost = float(sum(_usd(r["cost_usd"]) for _, r in seen))
    return tokens, cost


def _measure(metric: str, rows: list[tuple[State, State | None]], local: bool) -> State:
    seen = [(step, result) for step, result in rows if result is not None]
    count = len(seen)
    tokens, cost = _usage(seen, local)
    coverage = metric == "w1_receipts"
    grades = [] if coverage else [r["original"]["passed"] for _, r in seen]
    if not all(isinstance(value, bool) for value in grades):
        raise ValueError("invalid_w1_grade")
    passed = sum(grades) if grades else None
    samples = {}
    if grades:
        for step, result in seen:
            digest = (result if local else step)["prompt_sha256"]
            sample = fingerprint(
                [step["case"], step["variant"], step.get("field"), digest]
            )
            samples[sample] = result["original"]["passed"]
    return {
        "_samples": samples if len(samples) == len(grades) else {},
        "metric": metric,
        "value": count if coverage else passed,
        "total": len(rows) if coverage else count,
        "planned": len(rows),
        "units": len({s["case"] for s, _ in seen}),
        "tokens": sum(t for t in tokens if t is not None)
        if tokens and None not in tokens
        else None,
        "cost_usd": cost,
    }


def _verify_prompt(plan: State, result: State, step: State, local: bool) -> None:
    digest = (result if local else step)["prompt_sha256"]
    if fingerprint(plan["instructions"][digest]) != digest or "original" not in result:
        raise ValueError("invalid_w1_evidence")


def _group_steps(
    plan: State, saved: State, local: bool
) -> dict[str, dict[str, list[tuple[State, State | None]]]]:
    versions = plan.get("versions")
    groups: dict[str, dict[str, list[tuple[State, State | None]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    keys = set()
    for step in plan["steps" if local else "rows"]:
        key = step["id" if local else "key"]
        if key in keys:
            raise ValueError("duplicate_w1_step")
        keys.add(key)
        result = saved.get(key)
        if versions and result is not None:
            _verify_prompt(plan, result, step, local)
        metric = _metric(step, local, bool(versions))
        groups[step["model"]][metric].append((step, result))
    if saved.keys() - keys:
        raise ValueError("unknown_w1_step")
    return groups


def _profiles(
    plan: State, saved: State, run: str, created: float, *, local: bool
) -> list[State]:
    versions = plan.get("versions")
    protocol = "sal-w1/legacy"
    if versions:
        protocol = f"sal-w1/{versions['scorer']}/{fingerprint(versions)[:12]}"
    groups = _group_steps(plan, saved, local)
    output = []
    for model, metrics in groups.items():
        identity = plan["identities"][model] if local else {}
        config = plan["parameters"]
        if not local:
            config = {**config, "provider": plan["providers"][model]}
        output.append(
            {
                "model": identity.get("artifact") or model,
                "revision": revision(identity),
                "backend": identity.get("provider")
                or ("ollama" if local else "openrouter"),
                "configuration": configuration(config),
                "evidence": [
                    dict(
                        source="local" if local else "openrouter",
                        run=run,
                        created=created,
                        protocol=protocol,
                        _scope=fingerprint(versions),
                        dimension="communication",
                        **_measure(metric, rows, local),
                    )
                    for metric, rows in metrics.items()
                ],
            }
        )
    return output


def _remote_profiles(store: Any, output: list[State]) -> int:
    skipped = 0
    store._access(OWNER, "language.remote")
    store._safe_root()
    directory = store.root / "language-remote"
    if directory.is_dir() and not directory.is_symlink():
        for folder in directory.iterdir():
            try:
                path = _path(directory, folder.name)
                if path.is_file():
                    plan, saved = _remote_archive(store, folder.name)
                    if saved:
                        output.extend(
                            _profiles(
                                plan,
                                saved,
                                folder.name,
                                path.stat().st_mtime,
                                local=False,
                            )
                        )
            except _INVALID:
                skipped += 1
    return skipped


def collect(store: Any) -> tuple[list[State], int]:
    archive = LanguageStore(store)
    output = []
    skipped = 0
    for item in archive.history():
        if "w2_seed" in item["config"]:
            continue
        try:
            plan = archive.get(item["id"])
            if plan["protocol"] == "sal-w1" and plan["results"]:
                output.extend(
                    _profiles(
                        plan, plan["results"], item["id"], item["created"], local=True
                    )
                )
        except _INVALID:
            skipped += 1
    skipped += _remote_profiles(store, output)
    return output, skipped
