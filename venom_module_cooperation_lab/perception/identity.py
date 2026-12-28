"""Offline V08 identity evaluation using separately frozen metadata and labels."""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator

from ..language.research_cli import limited
from . import V1, Id

Method = Literal["I0", "I1", "I2", "I3"]
Outcome = Literal["correct", "wrong", "unjustified", "abstain", "missing"]
Truth = Literal["present", "absent", "ambiguous"]
METHODS: tuple[Method, ...] = ("I0", "I1", "I2", "I3")
DEFAULT_METHODS: tuple[Method, ...] = ("I0", "I1", "I2")
TRUTHS: tuple[Truth, ...] = ("present", "absent", "ambiguous")
OUTCOMES: tuple[Outcome, ...] = (
    "correct",
    "wrong",
    "unjustified",
    "abstain",
    "missing",
)


class IdentityQuery(V1):
    query_id: Id
    session_id: Id
    split: Literal["dev", "test"]
    reference_origin_id: Id
    candidate_ids: tuple[Id, ...]

    @model_validator(mode="after")
    def unique_candidates(self) -> Self:
        if len(set(self.candidate_ids)) != len(self.candidate_ids):
            raise ValueError("duplicate candidate ID")
        return self


class IdentityDecision(V1):
    query_id: Id
    method: Method
    candidate_id: Id | None


class IdentityLabel(V1):
    query_id: Id
    truth: Truth
    target_candidate_id: Id | None

    @model_validator(mode="after")
    def absent_has_no_target(self) -> Self:
        if self.truth == "absent" and self.target_candidate_id is not None:
            raise ValueError("absent query has a target candidate")
        return self


def _index[T: IdentityQuery | IdentityLabel](records: list[T]) -> dict[str, T]:
    indexed = {record.query_id: record for record in records}
    if len(indexed) != len(records):
        raise ValueError("duplicate query ID")
    return indexed


def _index_decisions(
    decisions: list[IdentityDecision],
    queries: dict[str, IdentityQuery],
    methods: tuple[Method, ...],
) -> dict[tuple[str, Method], IdentityDecision]:
    indexed: dict[tuple[str, Method], IdentityDecision] = {}
    for decision in decisions:
        query = queries.get(decision.query_id)
        if query is None or decision.method not in methods:
            raise ValueError("decision outside manifest")
        if (
            decision.candidate_id is not None
            and decision.candidate_id not in query.candidate_ids
        ):
            raise ValueError("decision candidate outside query")
        key = (decision.query_id, decision.method)
        if key in indexed:
            raise ValueError("duplicate method decision")
        indexed[key] = decision
    return indexed


def _outcome(decision: IdentityDecision | None, label: IdentityLabel) -> Outcome:
    if decision is None:
        return "missing"
    if decision.candidate_id is None:
        return "abstain"
    if label.truth == "ambiguous":
        return "unjustified"
    if label.truth == "present" and decision.candidate_id == label.target_candidate_id:
        return "correct"
    return "wrong"


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _paired(
    baseline: list[Outcome], compared: list[Outcome], present: int
) -> dict[str, object]:
    pairs = list(zip(baseline, compared, strict=True))
    gained = sum(old != "correct" and new == "correct" for old, new in pairs)
    lost = sum(old == "correct" and new != "correct" for old, new in pairs)
    complete_pairs = sum("missing" not in pair for pair in pairs)
    return {
        "gained": gained,
        "lost": lost,
        "net": gained - lost,
        "gain_rate_all": _rate(gained - lost, len(pairs)),
        "gain_rate_present": _rate(gained - lost, present),
        "complete_pairs": complete_pairs,
        "missing_pairs": len(pairs) - complete_pairs,
    }


def _summarize(
    query_ids: list[str],
    labels: dict[str, IdentityLabel],
    decisions: dict[tuple[str, Method], IdentityDecision],
    methods: tuple[Method, ...],
) -> dict[str, object]:
    total = len(query_ids)
    query_labels = [labels[query_id] for query_id in query_ids]
    truth_counts = Counter(label.truth for label in query_labels)
    present_without_candidate = sum(
        label.truth == "present" and label.target_candidate_id is None
        for label in query_labels
    )
    outcomes = {
        method: [
            _outcome(decisions.get((query_id, method)), labels[query_id])
            for query_id in query_ids
        ]
        for method in methods
    }
    results: dict[str, object] = {}
    for method, method_outcomes in outcomes.items():
        counts = Counter(method_outcomes)
        by_truth = Counter(
            (label.truth, outcome)
            for label, outcome in zip(query_labels, method_outcomes, strict=True)
        )
        unnecessary_abstain = sum(
            outcome == "abstain"
            and label.truth == "present"
            and label.target_candidate_id is not None
            for label, outcome in zip(query_labels, method_outcomes, strict=True)
        )
        selected = counts["correct"] + counts["wrong"] + counts["unjustified"]
        results[method] = {
            "counts": {outcome: counts[outcome] for outcome in OUTCOMES},
            "counts_by_truth": {
                truth: {outcome: by_truth[truth, outcome] for outcome in OUTCOMES}
                for truth in TRUTHS
            },
            "necessary_abstain": counts["abstain"] - unnecessary_abstain,
            "unnecessary_abstain": unnecessary_abstain,
            "correct_rate_all": _rate(counts["correct"], total),
            "recovery_rate_present": _rate(counts["correct"], truth_counts["present"]),
            "precision": _rate(counts["correct"], selected),
            "false_selections": counts["wrong"] + counts["unjustified"],
            "complete": counts["missing"] == 0,
        }
    return {
        "queries": total,
        "truth_counts": {truth: truth_counts[truth] for truth in TRUTHS},
        "present_without_candidate": present_without_candidate,
        "complete": all("missing" not in values for values in outcomes.values()),
        "methods": results,
        "paired_to_I0": {
            method: _paired(outcomes["I0"], outcomes[method], truth_counts["present"])
            for method in methods
            if method != "I0"
        },
    }


def evaluate_identity(
    queries: list[IdentityQuery],
    decisions: list[IdentityDecision],
    labels: list[IdentityLabel],
    methods: tuple[Method, ...] = DEFAULT_METHODS,
) -> dict[str, object]:
    """Score one fixed split, preserving missing decisions in every denominator."""
    if not queries:
        raise ValueError("empty query manifest")
    if len({query.split for query in queries}) != 1:
        raise ValueError("mixed query splits")
    if (
        "I0" not in methods
        or len(set(methods)) != len(methods)
        or not set(methods) <= set(METHODS)
    ):
        raise ValueError("invalid methods")
    query_index = _index(queries)
    label_index = _index(labels)
    if set(query_index) != set(label_index):
        raise ValueError("label coverage differs from manifest")
    for query_id, label in label_index.items():
        if (
            label.target_candidate_id is not None
            and label.target_candidate_id not in query_index[query_id].candidate_ids
        ):
            raise ValueError("label candidate outside query")
    decision_index = _index_decisions(decisions, query_index, methods)
    sessions: dict[str, list[str]] = {}
    for query in queries:
        sessions.setdefault(query.session_id, []).append(query.query_id)
    return {
        "version": 1,
        "split": queries[0].split,
        "overall": _summarize(list(query_index), label_index, decision_index, methods),
        "sessions": {
            session: _summarize(query_ids, label_index, decision_index, methods)
            for session, query_ids in sessions.items()
        },
    }


def _load[T: V1](path: Path, model: type[T], root: Path | None) -> list[T]:
    data = limited(path, 64 * 1024**2, root).decode("utf-8")
    return [
        model.model_validate_json(line) for line in data.split("\n") if line.strip()
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, help="Additional trusted evidence directory"
    )
    parser.add_argument("--queries", required=True, type=Path)
    parser.add_argument("--decisions", required=True, type=Path)
    parser.add_argument("--labels", required=True, type=Path)
    parser.add_argument(
        "--methods", nargs="+", choices=METHODS, default=DEFAULT_METHODS
    )
    args = parser.parse_args(argv)
    try:
        summary = evaluate_identity(
            _load(args.queries, IdentityQuery, args.root),
            _load(args.decisions, IdentityDecision, args.root),
            _load(args.labels, IdentityLabel, args.root),
            tuple(args.methods),
        )
    except (OSError, ValueError):
        print("Invalid identity evaluation inputs.", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
