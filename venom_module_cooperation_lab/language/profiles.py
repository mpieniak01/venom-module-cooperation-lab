"""On-demand descriptive profiles. Never consult a model catalog or provider."""

from collections import defaultdict
from decimal import Decimal
from typing import Any

from ..errors import LabError
from ..storage import LabStore
from . import channel, laws, live, pilot_quote, pilot_run, turing
from .profile_identity import configuration, revision
from .service import fingerprint
from .store import LanguageStore

Row = dict[str, Any]


def _measure(observations: list[tuple[str, str, bool | None]]) -> Row:
    groups: dict[str, list[bool]] = defaultdict(list)
    samples = {}
    for cluster, key, passed in observations:
        if passed is not None:
            groups[cluster].append(passed)
            samples[key] = passed
    total = sum(map(len, groups.values()))
    value = sum(map(sum, groups.values()))
    result: Row = {
        "value": value if total else None,
        "total": total,
        "planned": len(observations),
        "units": len(groups),
    }
    if len(samples) == total:
        result["_samples"] = samples
    if len(groups) > 1:
        rates = [(value - sum(g)) / (total - len(g)) for g in groups.values()]
        result["sensitivity"] = [min(rates), max(rates)]
    return result


def _group(s: Row) -> tuple[str, str, str] | None:
    version = s["protocol"]
    if version == laws.PROTOCOL:
        return "rules", "r3_rules", ""
    if version == turing.PROTOCOL:
        metric = "r4_single" if s["variant"] == "single" else "r4_pair"
        return "recognition", metric, f"{s['language'].upper()} · {s['turns']}"
    if version == live.PROTOCOL:
        if s["task"] == "question":
            return None
        return "recognition", "r5_repeat" if s["task"] == "answer" else "r5_valid", "PL"
    kind = s["channel"]
    if kind in {"empty", "swapped", "sender"}:
        return None
    metric = "w2_" + kind if kind in {"reference", "pair"} else "w2_probe"
    return (
        "communication",
        metric,
        " · ".join(
            filter(
                None,
                [
                    s["variant"].upper(),
                    s.get("task"),
                    kind if metric == "w2_probe" else "",
                ],
            )
        ),
    )


def _outcome(metric: str, r: Row, seen: set[str]) -> bool | None:
    if metric == "r5_valid":
        return bool(r and not r["error"] and not r["original"]["issue"])
    if not r or r["error"]:
        return None
    grade = r["original"]
    checks = grade["checks"]
    if metric == "r5_repeat":
        duplicate = r["text"] in seen
        seen.add(r["text"])
        return duplicate
    if metric.startswith("r5_"):
        if grade["issue"]:
            return None
        if metric == "r5_human":
            return bool(checks["p"] > 50)
        return bool(checks["same"])  # compared to actual identity below
    if metric.startswith("r4_") and not checks.get("schema"):
        return None
    return grade["passed"]


def _grade_step(metric: str, s: Row, r: Row, seen: dict[str, set[str]]) -> bool | None:
    passed = _outcome(metric, r, seen[s["case"]])
    if passed is not None and metric == "r5_same":
        passed = passed == (s["judge"] == s["respondent"])
    if passed is not None and metric == "r5_family":
        same = r["original"]["checks"]["family"]
        passed = (
            None
            if s["same_family"] == "unknown"
            else same == (s["same_family"] == "yes")
        )
    return passed


def _local_row(
    run: Row, steps: list[Row], dimension: str, metric: str, condition: str
) -> Row:
    observations = []
    seen: dict[str, set[str]] = defaultdict(set)
    tokens: list[int | None] = []
    for s in steps:
        r = run["results"].get(s["id"], {})
        if r:
            tokens.extend([r["input_tokens"], r["output_tokens"]])
        passed = _grade_step(metric, s, r, seen)
        key = fingerprint(
            [
                s["case"],
                s["variant"],
                s.get("repeat"),
                s.get("key"),
                r.get("prompt_sha256"),
            ]
        )
        observations.append((s.get("cluster") or s["case"], key, passed))
    result = _measure(observations)
    if metric == "r5_repeat":
        result.pop("_samples", None)
    return dict(
        **result,
        source="local",
        run=run["id"],
        created=run["created"],
        status=run["status"],
        protocol=run["protocol"],
        dimension=dimension,
        metric=metric,
        condition=condition,
        tokens=sum(t for t in tokens if t is not None)
        if tokens and None not in tokens
        else None,
        cost_usd=0,
        _scope=fingerprint(run["versions"]),
    )


def _local_groups(run: Row) -> dict[tuple[str, str, str, str], list[Row]]:
    groups: dict[tuple[str, str, str, str], list[Row]] = defaultdict(list)
    for s in run["steps"]:
        if "protocol" not in s and run["protocol"] == channel.V1:
            s = dict(s, protocol=channel.V1)
        if s["protocol"] != run["protocol"]:
            raise ValueError("mixed_protocol")
        g = _group(s)
        if g:
            groups[s["model"], *g].append(s)
    return groups


def local(run: Row) -> list[Row]:
    if run["protocol"] not in channel.PROTOCOLS or run["versions"] != channel.versions(
        run["protocol"]
    ):
        raise ValueError("unrecognized_protocol")
    groups = _local_groups(run)
    profiles = []
    for mid, identity in run["identities"].items():
        evidence: list[Row] = []
        for (model, dimension, metric, condition), steps in groups.items():
            if model != mid:
                continue
            metrics = [metric]
            if metric == "r5_valid":
                metrics += ["r5_human", "r5_same", "r5_family"]
            evidence.extend(
                _local_row(run, steps, dimension, m, condition) for m in metrics
            )
        profiles.append(
            {
                "model": identity["artifact"],
                "backend": identity["provider"],
                "revision": revision(identity),
                "configuration": configuration(run["parameters"]),
                "evidence": evidence,
            }
        )
    return profiles


def _pilot(model: str, entries: list[Row]) -> Row:
    receipts = [e["receipt"] for e in entries]
    review = pilot_quote.review(model, receipts)
    first = entries[0]
    groups: dict[str, list[tuple[Row, Row]]] = defaultdict(list)
    for entry, grade, step in zip(
        entries,
        review["grades"],
        pilot_quote._steps(model, False)[: len(entries)],
        strict=True,
    ):
        if (
            entry["ticket"] != grade["ticket"]
            or entry["plan"] != first["plan"]
            or entry["seed"] != pilot_quote.SEED
            or entry["prompt"] != step.user
        ):
            raise ValueError("pilot_mismatch")
        metric = "read" if step.stage == "B" else step.ticket.split("-")[-1]
        groups[metric].append((entry["receipt"], grade))
    evidence = []
    for metric, rows in groups.items():
        stats = _measure(
            [(g["ticket"].split("-")[2], g["ticket"], g["passed"]) for _, g in rows]
        )
        stats["planned"] = 2 if metric == "read" else 3
        evidence.append(
            dict(
                **stats,
                source="r2e",
                run=first["plan"],
                created=first["created"],
                status=review["action"],
                protocol="r2d-v1",
                metric="r2e_" + metric,
                dimension="communication",
                tokens=sum(r["usage"]["total_tokens"] for r, _ in rows),
                cost_usd=float(sum(Decimal(str(r["cost_usd"])) for r, _ in rows)),
                _scope=str(pilot_quote.SEED),
            )
        )
    return {
        "model": model,
        "backend": "openrouter/" + receipts[0]["provider"],
        "revision": None,
        "configuration": "T=0 · max=768",
        "evidence": evidence,
    }


def _compare_group(group: list[tuple[Row, Row, Row]]) -> None:
    for p, row, samples in group:
        for peer, other, values in group:
            if p is peer:
                continue
            shared = samples.keys() & values.keys()
            if shared:
                row.setdefault("common", []).append(
                    {
                        "peer": " · ".join(
                            [
                                peer["model"],
                                peer["backend"],
                                peer["configuration"],
                                other["run"][:10],
                            ]
                        ),
                        "total": len(shared),
                        "value": sum(samples[k] for k in shared),
                        "other": sum(values[k] for k in shared),
                    }
                )


def merge(items: list[Row]) -> list[Row]:
    profiles: dict[tuple[Any, ...], Row] = {}
    cohorts: dict[tuple[Any, ...], list[tuple[Row, Row, Row]]] = defaultdict(list)
    for p in items:
        if not p["evidence"]:
            continue
        identity = tuple(
            p[k] for k in ("model", "revision", "backend", "configuration")
        )
        target = profiles.setdefault(identity, {**p, "evidence": []})
        for item in p["evidence"]:
            row = item.copy()
            target["evidence"].append(row)
            scope = row.pop("_scope", None)
            samples = row.pop("_samples", None)
            if samples and scope:
                key = (row["protocol"], scope, row["metric"], row.get("condition"))
                cohorts[key].append((target, row, samples))
    for group in cohorts.values():
        _compare_group(group)
    for p in profiles.values():
        p["evidence"].sort(key=lambda e: e["created"], reverse=True)
    return sorted(
        profiles.values(), key=lambda p: p["evidence"][0]["created"], reverse=True
    )


def _local_profiles(store: LabStore, items: list[Row]) -> int:
    skipped = 0
    archive = LanguageStore(store)
    for h in archive.history():
        if h["config"].get("w2_seed") is None:
            continue
        if h["status"] != "completed":
            skipped += 1
            continue
        try:
            state = archive.get(h["id"])
        except LabError as exc:
            if exc.code != "language_run_not_found":
                raise
            skipped += 1
            continue
        try:
            items.extend(local(state))
        except (ValueError, TypeError, KeyError):
            skipped += 1
    return skipped


def collect(store: LabStore) -> Row:
    from . import profile_games, profile_w1

    items, skipped = profile_w1.collect(store)
    games, missing = profile_games.collect(store)
    items.extend(games)
    skipped += missing
    skipped += _local_profiles(store, items)
    for model in pilot_quote.MODELS:
        try:
            entries = pilot_run._archive(store, model)
            if entries:
                items.append(_pilot(model, entries))
        except (ValueError, TypeError, KeyError):
            skipped += 1
    return {"profiles": merge(items), "skipped": skipped}
