"""Offline identity evaluation using separately frozen metadata and labels."""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator

from ..language.research_cli import limited
from . import V1, Id, NonNegative

Method = Literal["I0", "I1", "I2", "I3", "I4"]
EvidenceStatus = Literal[
    "reference_unavailable",
    "candidate_missing",
    "candidate_unavailable",
    "insufficient_evidence",
    "ambiguous",
    "supported",
]
Outcome = Literal["correct", "wrong", "unjustified", "abstain", "missing"]
Truth = Literal["present", "absent", "ambiguous"]
METHODS: tuple[Method, ...] = ("I0", "I1", "I2", "I3", "I4")
EVIDENCE_STATUSES: tuple[EvidenceStatus, ...] = (
    "reference_unavailable",
    "candidate_missing",
    "candidate_unavailable",
    "insufficient_evidence",
    "ambiguous",
    "supported",
)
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


class IdentityEvidence(V1):
    query_id: Id
    method: Method
    status: EvidenceStatus
    elapsed_ms: NonNegative | None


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


def _validated_manifest(
    queries: list[IdentityQuery], methods: tuple[Method, ...]
) -> dict[str, IdentityQuery]:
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
    return _index(queries)


def _sessions(queries: list[IdentityQuery]) -> dict[str, list[str]]:
    sessions: dict[str, list[str]] = {}
    for query in queries:
        sessions.setdefault(query.session_id, []).append(query.query_id)
    return sessions


def evaluate_identity(
    queries: list[IdentityQuery],
    decisions: list[IdentityDecision],
    labels: list[IdentityLabel],
    methods: tuple[Method, ...] = DEFAULT_METHODS,
) -> dict[str, object]:
    """Score one fixed split, preserving missing decisions in every denominator."""
    query_index = _validated_manifest(queries, methods)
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
    sessions = _sessions(queries)
    return {
        "version": 1,
        "split": queries[0].split,
        "overall": _summarize(list(query_index), label_index, decision_index, methods),
        "sessions": {
            session: _summarize(query_ids, label_index, decision_index, methods)
            for session, query_ids in sessions.items()
        },
    }


def _index_evidence(
    evidence: list[IdentityEvidence],
    queries: dict[str, IdentityQuery],
    methods: tuple[Method, ...],
    decisions: dict[tuple[str, Method], IdentityDecision],
) -> dict[tuple[str, Method], IdentityEvidence]:
    indexed: dict[tuple[str, Method], IdentityEvidence] = {}
    for record in evidence:
        query = queries.get(record.query_id)
        if query is None or record.method not in methods:
            raise ValueError("evidence outside manifest")
        key = (record.query_id, record.method)
        if key in indexed:
            raise ValueError("duplicate method evidence")
        if query.candidate_ids:
            if record.status == "candidate_missing":
                raise ValueError("candidate missing with nonempty candidate manifest")
        elif record.status not in ("reference_unavailable", "candidate_missing"):
            raise ValueError("evidence status requires a candidate")
        decision = decisions.get(key)
        if decision is not None and (decision.candidate_id is not None) != (
            record.status == "supported"
        ):
            raise ValueError("evidence status differs from decision")
        indexed[key] = record
    return indexed


def _elapsed_summary(values: list[float]) -> dict[str, object]:
    ordered = sorted(values)
    count = len(ordered)
    if not count:
        return {"count": 0, "p50": None, "p95": None, "max": None}
    lower = ordered[(count - 1) // 2]
    upper = ordered[count // 2]
    # Signed paired deltas may span the full finite floating-point range.
    p50 = (lower + upper) / 2 if lower < 0 < upper else lower + (upper - lower) / 2
    # Nearest rank: ceil(0.95 * count) == count - floor(count / 20).
    p95_index = count - count // 20 - 1
    return {
        "count": count,
        "p50": p50,
        "p95": ordered[p95_index],
        "max": ordered[-1],
    }


def _method_observability(
    query_ids: list[str],
    method: Method,
    evidence: dict[tuple[str, Method], IdentityEvidence],
    decisions: dict[tuple[str, Method], IdentityDecision],
) -> dict[str, object]:
    rows = [
        evidence[key]
        for query_id in query_ids
        if (key := (query_id, method)) in evidence
    ]
    method_decisions = [
        decisions[key]
        for query_id in query_ids
        if (key := (query_id, method)) in decisions
    ]
    statuses = Counter(row.status for row in rows)
    times = [row.elapsed_ms for row in rows if row.elapsed_ms is not None]
    selected = sum(decision.candidate_id is not None for decision in method_decisions)
    missing_evidence = len(query_ids) - len(rows)
    missing_decisions = len(query_ids) - len(method_decisions)
    return {
        "status_counts": {status: statuses[status] for status in EVIDENCE_STATUSES},
        "missing_evidence": missing_evidence,
        "missing_decisions": missing_decisions,
        "selected": selected,
        "abstained": len(method_decisions) - selected,
        "timing_missing": len(query_ids) - len(times),
        "elapsed_ms": _elapsed_summary(times),
        "complete": missing_evidence == missing_decisions == 0,
    }


def _summarize_observability(
    query_ids: list[str],
    queries: dict[str, IdentityQuery],
    evidence: dict[tuple[str, Method], IdentityEvidence],
    decisions: dict[tuple[str, Method], IdentityDecision],
    methods: tuple[Method, ...],
) -> dict[str, object]:
    return {
        "queries": len(query_ids),
        "queries_without_candidates": sum(
            not queries[query_id].candidate_ids for query_id in query_ids
        ),
        "methods": {
            method: _method_observability(query_ids, method, evidence, decisions)
            for method in methods
        },
    }


def evaluate_observability(
    queries: list[IdentityQuery],
    decisions: list[IdentityDecision],
    evidence: list[IdentityEvidence],
    methods: tuple[Method, ...] = DEFAULT_METHODS,
) -> dict[str, object]:
    """Summarize method availability and elapsed costs without identity truth."""
    query_index = _validated_manifest(queries, methods)
    decision_index = _index_decisions(decisions, query_index, methods)
    evidence_index = _index_evidence(evidence, query_index, methods, decision_index)
    return {
        "version": 1,
        "split": queries[0].split,
        "physical_identity_truth_available": False,
        "observability": {
            "overall": _summarize_observability(
                list(query_index), query_index, evidence_index, decision_index, methods
            ),
            "sessions": {
                session: _summarize_observability(
                    query_ids, query_index, evidence_index, decision_index, methods
                )
                for session, query_ids in _sessions(queries).items()
            },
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
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument(
        "--methods", nargs="+", choices=METHODS, default=DEFAULT_METHODS
    )
    args = parser.parse_args(argv)
    try:
        if args.labels is None and args.evidence is None:
            raise ValueError("labels or evidence required")
        queries = _load(args.queries, IdentityQuery, args.root)
        decisions = _load(args.decisions, IdentityDecision, args.root)
        methods = tuple(args.methods)
        if args.evidence is not None:
            summary = evaluate_observability(
                queries,
                decisions,
                _load(args.evidence, IdentityEvidence, args.root),
                methods,
            )
        else:
            summary = {}
        if args.labels is not None:
            labeled = evaluate_identity(
                queries,
                decisions,
                _load(args.labels, IdentityLabel, args.root),
                methods,
            )
            if args.evidence is not None:
                labeled["observability"] = summary["observability"]
                labeled["physical_identity_truth_available"] = True
            summary = labeled
    except (OSError, ValueError):
        print("Invalid identity evaluation inputs.", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
