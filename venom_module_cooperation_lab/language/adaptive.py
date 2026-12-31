"""Plan the R2b read probe from immutable evidence. No model calls."""

import json
from typing import TYPE_CHECKING

from ..errors import LabError
from . import channel, l2, path_budget, read_probe, split_probe
from .store import State

if TYPE_CHECKING:
    from .service import LanguageService


def _verify_rows(run: State) -> None:
    for step in run["steps"]:
        row = run["results"][step["id"]]
        if row["error"] or row["original"] != channel.score(step, row):
            raise LabError("language_plan_changed")


def _verify_run(
    service: "LanguageService", run: State, frozen: State, read: bool
) -> None:
    from .service import fingerprint

    service._check_scores(run)
    service._verify_evidence(run, run)
    signature = {k: run[k] for k in frozen}
    if read:
        signature["basis"] = run["basis"]
    else:
        signature["prompts"] = fingerprint(
            [(s, channel.render(s, "<raw>")) for s in run["steps"]]
        )
    if fingerprint(signature) != run["digest"]:
        raise LabError("language_plan_changed")
    if run["done"] != run["calls"]:
        raise LabError("language_evidence_incomplete")
    _verify_rows(run)


def _candidate(
    service: "LanguageService", item: State, model: str, frozen: State
) -> State | None:
    cfg = item["config"]
    if (
        item["status"] != "completed"
        or cfg.get("models") != [model]
        or cfg.get("w2_profile") not in {"relations", "read"}
    ):
        return None
    run = service.store.get(item["id"])
    if (
        run["identities"] != frozen["identities"]
        or run["parameters"] != frozen["parameters"]
    ):
        return None
    return run


def _skip_run(
    run: State, read: bool, found: State | None, frozen: State, seen: set[str]
) -> bool:
    if read:
        return found is not None or run["config"] != frozen["config"]
    return run["protocol"] != l2.PROTOCOL or run["digest"] in seen


def _evidence(
    service: "LanguageService", frozen: State, steps: list[dict[str, str]]
) -> tuple[list[State], State | None]:
    from .service import fingerprint

    model = steps[0]["model"]
    prior = []
    found = None
    exposed = False
    seen: set[str] = set()
    for item in service.store.history():
        run = _candidate(service, item, model, frozen)
        if not run:
            continue
        read = run["protocol"] == read_probe.PROTOCOL
        if _skip_run(run, read, found, frozen, seen):
            continue
        _verify_run(service, run, frozen, read)
        if read:
            if any(run[k] != v for k, v in frozen.items()):
                raise LabError("language_plan_changed")
            found = run
            continue
        if any(s["key"] == steps[0]["key"] for s in run["steps"]):
            exposed = True
            continue
        seen.add(run["digest"])
        report = channel.report(run["steps"], run["results"])
        prior.append(
            {
                "run_id": run["id"],
                "plan": run["digest"],
                "results": fingerprint(run["results"]),
                "formats": {
                    v["variant"]: {
                        "sender": v["channels"]["sender"]["passed"],
                        "planned": v["channels"]["sender"]["planned"],
                        "exchange_tokens": v["exchange_tokens"],
                    }
                    for v in report["channel"]
                },
            }
        )
    if exposed and not found:
        raise LabError("read_case_already_exposed")
    return prior, found


def next_plan(prior: list[State], run: State) -> State:
    """Select at most two strict senders alongside the EN reference."""
    reports = read_probe.report(run["steps"], run["results"])["read_probe"]
    passed = {r["variant"] for r in reports if r["passed"]}
    diagnostics = {
        r["variant"]: r["recommendation"] for r in reports if not r["passed"]
    }
    choices = []
    for fmt in sorted(passed - {"en"}):
        history = [p["formats"][fmt] for p in prior]
        if not history:
            diagnostics[fmt] = "check_sender"
        elif not all(h["sender"] == h["planned"] for h in history):
            diagnostics[fmt] = "diagnose_sender"
        else:
            choices.append((sum(h["exchange_tokens"] for h in history), fmt))
    variants = (
        ["en", *[fmt for _, fmt in sorted(choices)[:2]]]
        if choices and "en" in passed
        else []
    )
    return {
        "stage": "C" if variants else "D",
        "variants": variants,
        "diagnostics": diagnostics,
        "tasks": ["route_only", "sum_only"] if variants else [],
        "role": "B",
        "input": "reference",
        "planned_calls": len(variants) * 2,
        "requires_new_plan": True,
    }


def preview(
    service: "LanguageService",
    frozen: State,
    steps: list[dict[str, str]],
    done: int = 0,
) -> State:
    from .service import fingerprint

    model = steps[0]["model"]
    # Compare exactly what the JSON archive persists (e.g. tuple of allowed outputs).
    frozen = json.loads(json.dumps(frozen))
    prior, found = _evidence(service, frozen, steps)
    budget = path_budget.summary(service.store.base, "ollama", model)
    remaining = min(
        budget["max_calls"] - budget["calls"],
        budget["stage_limits"]["B"] - budget["stages"]["B"],
    )
    if found:
        return {
            **frozen,
            "digest": found["digest"],
            "reuse": found["id"],
            "basis": found["basis"],
            "calls": 0,
            "comparisons": 0,
            "budget": budget,
            "api_cost_usd": 0,
            "decision": next_plan(found["basis"], found),
        }
    signature = {**frozen, "basis": prior}
    blocked = budget["pending"] or budget["blocked"] or remaining < len(steps) - done
    return {
        **signature,
        "digest": fingerprint(signature),
        "calls": len(steps),
        "comparisons": len(steps),
        "api_cost_usd": 0,
        "budget": budget,
        "blocked": blocked,
    }


def split_decision(run: State) -> State:
    successes: dict[str, dict[str, bool]] = {}
    for step in run["steps"]:
        successes.setdefault(step["variant"], {})[step["task"]] = run["results"][
            step["id"]
        ]["original"]["passed"]
    qualified = [v for v in run["config"]["variants"] if all(successes[v].values())]
    compare = qualified if "en" in qualified and len(qualified) > 1 else []
    return {
        "stage": "C" if compare else "D",
        "variants": compare,
        "outcomes": successes,
        "diagnostics": {
            v: [t for t, ok in results.items() if not ok]
            for v, results in successes.items()
            if not all(results.values())
        },
        "tasks": ["route_and_sum"] if compare else [],
        "planned_calls": len(compare),
        "requires_new_plan": True,
    }


def split_preview(
    service: "LanguageService", frozen: State, steps: list[dict[str, str]], done: int
) -> State:
    from .service import Matrix

    cfg = frozen["config"]
    parent = service.preview(
        Matrix.model_validate(
            dict(
                cfg,
                w2_profile="read",
                cases=read_probe.CASES,
                variants=read_probe.FORMATS,
            )
        )
    )
    decision = parent.get("decision", {})
    if (
        not parent.get("reuse")
        or decision.get("stage") != "C"
        or decision.get("variants") != cfg["variants"]
        or decision.get("planned_calls") != len(steps)
        or parent["identities"] != frozen["identities"]
        or {s["task"] for s in steps} != set(decision.get("tasks", []))
    ):
        raise LabError("read_evidence_required", 409)
    source = service.store.get(parent["reuse"])
    if any(s["key"] != source["steps"][0]["key"] for s in steps):
        raise LabError("language_plan_changed")
    return _followup(service, frozen, steps, done, parent, source)


def close_decision(run: State) -> State:
    outcomes = {
        s["id"]: run["results"][s["id"]]["original"]["passed"] for s in run["steps"]
    }
    combined = {
        s["variant"]: outcomes[s["id"]] for s in run["steps"] if s["stage"] == "C"
    }
    return {
        "stage": "closed",
        "planned_calls": 0,
        "outcomes": outcomes,
        "combined": combined,
        "compare_remote": all(combined.values()),
        "requires_new_plan": True,
    }


def close_preview(
    service: "LanguageService", frozen: State, steps: list[dict[str, str]], done: int
) -> State:
    from .service import Matrix

    cfg = frozen["config"]
    parent = service.preview(
        Matrix.model_validate(
            dict(
                cfg,
                w2_profile="split",
                cases=split_probe.CASES,
                variants=split_probe.FORMATS,
            )
        )
    )
    decision = parent.get("decision", {})
    if (
        not parent.get("reuse")
        or decision.get("variants") != ["en", "kv"]
        or decision.get("diagnostics", {}).get("csv") != ["route_only"]
        or parent["identities"] != frozen["identities"]
    ):
        raise LabError("split_evidence_required", 409)
    source = service.store.get(parent["reuse"])
    original = json.loads(source["steps"][0]["key"])
    for step in steps:
        rows = json.loads(step["key"])
        if sorted(rows, key=lambda r: r["id"]) != sorted(
            original, key=lambda r: r["id"]
        ) or (rows == original) != (step["stage"] == "C"):
            raise LabError("language_plan_changed")
    return _followup(service, frozen, steps, done, parent, source)


def _followup(
    service: "LanguageService",
    frozen: State,
    steps: list[dict[str, str]],
    done: int,
    parent: State,
    source: State,
) -> State:
    from .service import fingerprint

    cfg = frozen["config"]
    decision = parent["decision"]
    basis = {
        "run_id": source["id"],
        "plan": source["digest"],
        "results": fingerprint(source["results"]),
        "decision": decision,
    }
    signature = dict(frozen, basis=basis)
    digest = fingerprint(signature)
    budget = parent["budget"]
    plan = dict(signature, digest=digest, budget=budget, api_cost_usd=0)
    for item in service.store.history():
        if item["config"] != cfg or item["status"] != "completed":
            continue
        run = service.store.get(item["id"])
        service._check_scores(run)
        service._verify_evidence(run, run)
        if (
            run["digest"] != digest
            or fingerprint({k: run[k] for k in signature}) != digest
            or run["steps"] != steps
            or run["done"] != len(steps)
        ):
            raise LabError("language_plan_changed")
        _verify_rows(run)
        return dict(
            plan,
            calls=0,
            comparisons=0,
            reuse=run["id"],
            decision=close_decision(run)
            if cfg["w2_profile"] == "close"
            else split_decision(run),
        )
    blocked = (
        budget["pending"]
        or budget["blocked"]
        or budget["max_calls"] - budget["calls"] < len(steps) - done
    )
    for stage in ("C", "D"):
        count = sum(s.get("stage", "C") == stage for s in steps[done:])
        blocked |= budget["stage_limits"][stage] - budget["stages"][stage] < count
    return dict(plan, calls=len(steps), comparisons=len(steps), blocked=blocked)
