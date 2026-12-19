"""R10 paired local studies. Consume verified LanguageService snapshots only."""

from ..errors import LabError
from . import campaign, live
from .service import Matrix
from .store import State


def matrices(goal: str, models: list[str]) -> list[Matrix]:
    """R5 uses one shared dialogue schedule. Other studies isolate each model."""
    if len(models) != 2 or len(set(models)) != 2 or not all(models):
        raise LabError("invalid_language_matrix", 422)
    if goal == "live":
        return [
            Matrix(
                models=models,
                cases=["live01"],
                variants=live.FORMATS,
                w2_profile="live",
                w2_seed=20261227,
                max_new_tokens=768,
            )
        ]
    if goal not in ("exchange", "channel", "laws", "turing"):
        raise LabError("invalid_language_matrix", 422)
    batches = []
    for model in models:
        request = campaign.Campaign.model_validate(
            {"goal": goal, "model": model, "budget": 120}
        )
        matrix = campaign.target(request)
        if goal == "exchange":
            # Use the same two independent fixtures as the W1 format screen.
            matrix.cases = ["paired_workers_a", "paired_latency_a"]
        batches.append(matrix)
    return batches


def _exchange(report: State, batch: Matrix) -> State:
    rows = report["rows"]
    expected = {(c, v) for c in batch.cases for v in batch.variants}
    if (
        len(rows) != len(expected)
        or {(r["case"], r["variant"]) for r in rows} != expected
    ):
        return {}
    return {
        "planned": len(rows),
        "understood": sum(r["understood"] for r in rows),
        "passed": sum(r["passed"] for r in rows),
        "joint": sum(r["understood"] and r["passed"] for r in rows),
    }


def _judge(report: State, model: str) -> State:
    rows = [r for r in report["live"] if r["judge"] == model]
    valid = [r for r in rows if r["status"] == "valid"]
    # Shared dialogue costs cannot be assigned to individual judges.
    return dict(
        planned=len(rows),
        valid=len(valid),
        **{
            f"ai_{n}": sum(r["turns"] == str(n) and r["p"] < 50 for r in valid)
            for n in live.CHECKPOINTS
        },
    )


def _metrics(goal: str, batch: Matrix, snapshot: State, model: str) -> State:
    if (
        snapshot.get("status") != "completed"
        or snapshot.get("config") != batch.config()
        or not snapshot.get("calls")
        or snapshot["calls"] != snapshot.get("done")
    ):
        return {}
    report = snapshot["report"]
    if goal == "exchange":
        values = _exchange(report, batch)
    elif not report.get("complete"):
        return {}
    elif goal == "live":
        return _judge(report, model)
    elif goal == "channel":
        channels = [r["channels"] for r in report["channel"]]
        values = {
            "planned": sum(c["pair"]["planned"] for c in channels),
            "pair": sum(c["pair"]["passed"] for c in channels),
            "reference": sum(c["reference"]["passed"] for c in channels),
        }
    elif goal == "laws":
        counts = report["laws"]["overall"]
        values = {
            k: counts[k] for k in ("planned", "scorable", "passed", "over_refusal")
        }
    else:
        values = {
            k: sum(r[k] for r in report["turing"])
            for k in ("planned", "valid", "pairs_complete", "both_correct")
        }
    return {**values, "tokens": report.get("actual_tokens")} if values else {}


def _recommend(goal: str, first: State, second: State) -> str:
    if not first.get("planned") or first["planned"] != second.get("planned"):
        return "insufficient"
    if goal != "exchange":
        return "descriptive"
    # A preference requires perfect paired read + patch across the whole screen.
    a, b = first["joint"] == first["planned"], second["joint"] == second["planned"]
    if a and b:
        return "tie"
    if a or b:
        return "first" if a else "second"
    return "descriptive"


def decision(goal: str, models: list[str], snapshots: list[State]) -> State:
    """Missing or unmatched evidence is unknown, never a zero score."""
    batches = matrices(goal, models)
    sides = []
    for i, model in enumerate(models):
        slot = 0 if goal == "live" else i
        snapshot = snapshots[slot] if slot < len(snapshots) else {}
        sides.append(_metrics(goal, batches[slot], snapshot, model))
    first, second = sides
    return {
        "recommendation": _recommend(goal, first, second),
        "metrics": [
            {"key": k, "first": first.get(k), "second": second.get(k)}
            for k in first | second
        ],
        "limitation": goal,
    }
