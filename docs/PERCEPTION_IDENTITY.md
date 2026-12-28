# Offline identity evaluation

The identity evaluator compares independent cross-camera identification methods
using an immutable query manifest, method decisions, and independently prepared
ground truth. It operates on metadata and has no camera or model dependencies.

## Input contract (V1)

Each UTF-8 JSON Lines file contains one record per line. Use opaque candidate and
query IDs assigned at capture time without knowledge of the ground truth. The
three files have separate strict schemas. Introducing label fields into queries
or decisions is rejected.

Query manifest, for example `queries.jsonl`:

```json
{"version":1,"query_id":"q-01","session_id":"s-01","split":"test","reference_origin_id":"ref-01","candidate_ids":["c-01","c-02"]}
```

Decisions, for example `decisions.jsonl`:

```json
{"version":1,"query_id":"q-01","method":"I0","candidate_id":null}
{"version":1,"query_id":"q-01","method":"I1","candidate_id":"c-02"}
{"version":1,"query_id":"q-01","method":"I2","candidate_id":"c-01"}
```

A null decision means explicit abstention. An omitted method decision is counted
as missing. Optional I3 can be enabled using the explicit methods argument. Use
the same manifest and candidate IDs for all methods, including I0.

Independent labels, for example `labels.jsonl`:

```json
{"version":1,"query_id":"q-01","truth":"present","target_candidate_id":"c-02"}
```

Truth categories are present (the target exists in the candidate view), absent
(the target does not exist in that view), and ambiguous (there is insufficient
independent evidence to justify a selection). Present can have a null target ID
when the target is visible but candidate extraction failed. Absent requires a
null target ID. Ambiguous selections are always unjustified.

Prepare ground truth independently of method outputs. Assign development and
test sessions, physical exemplars and source captures to disjoint groups before
freezing query manifests. Store separate manifests, decisions, and labels for
each split. Freeze the candidate set and method outputs before opening test
labels. The evaluator accepts one split at a time and rejects extra or missing
labels, duplicate query IDs, candidate IDs or method records, unknown queries,
undeclared methods, invalid targets, and invalid decision candidates. It cannot
audit physical exemplar overlap or verify label provenance from opaque IDs.

## Run

From the module root, using the project's Python environment:

```sh
python -m venom_module_cooperation_lab.perception.identity \
  --queries queries.jsonl --decisions decisions.jsonl --labels labels.jsonl
```

Inputs must be regular files under the working directory or an explicit trusted
evidence directory supplied with `--root /path/to/evidence`. Symlinks and files
larger than 64 MiB are rejected.

The default comparison is I0/I1/I2. Append `--methods I0 I1 I2 I3` to include I3.
Malformed or inconsistent inputs return exit code 2 and a generic message,
without echoing the original records.

## Report

The JSON report contains results overall and separately for each session.
Outcomes are mutually exclusive:

- correct — selection matches the present query's independently labeled target.
- wrong — selection of the wrong instance or selection with an absent target.
- unjustified — any selection in an ambiguous query.
- abstain — explicit null decision.
- missing — omitted decision.

Correct rate uses all query IDs in the manifest, including absent, ambiguous,
and missing decisions. Recovery rate uses independently present queries.
Precision uses all selections (correct, wrong, and unjustified). An undefined
rate is reported as null. False selections count wrong plus unjustified.

Each method also reports outcome counts by truth category. The necessary
abstention count includes explicit abstention on absent or ambiguous queries,
and on present queries where candidate extraction did not find the target.
Unnecessary abstention means the target candidate was available in a present
query and the method explicitly abstained. Missing decisions are separate from
both counts. The `present_without_candidate` field counts extraction failures
independently of method decisions, including when a method selects the wrong
candidate.

Paired gain for each method against I0 counts new correct decisions, lost correct
decisions, net gain divided by all queries (`gain_rate_all`), and net gain
divided by all independently present queries (`gain_rate_present`). The
present denominator includes extraction failures and missing decisions. If it
is zero, the gain rate is null. The report also includes complete and missing
pairs. A missing decision is never credited as correct. An incomplete report
is insufficient for formal method acceptance, even if its exploratory net gain
is positive.

This evaluator measures identity against frozen metadata. The caller stages
independent labels, verifies split isolation, and applies the physical
freshness, geometry, safety, and cost gates separately.
