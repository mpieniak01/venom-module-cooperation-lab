# Offline identity evaluation

The identity evaluator compares independent cross-camera identification methods
using an immutable query manifest, method decisions, and independently prepared
ground truth. It operates on metadata and has no camera or model dependencies.

## Input contract (V1)

Each UTF-8 JSON Lines file contains one record per line. Use opaque candidate and
query IDs assigned at capture time without knowledge of the ground truth. The
input files have separate strict schemas. Introducing label fields into queries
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
as missing. Optional I3 and I4 can be enabled using the explicit methods
argument. Use the same manifest and candidate IDs for all methods, including I0.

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

## V09 larger-region comparison and observability

I4 is an optional larger-region identity method. Include it explicitly with
`--methods I0 I1 I2 I3 I4` or another subset containing I0. Method inputs can differ
in the amount of surrounding visual context used to score a candidate, while
the manifest and candidate IDs remain identical. The evaluator does not itself
compute image features.

An optional `--evidence evidence.jsonl` file carries one strict V1 record per
query and method. Example:

```json
{"version":1,"query_id":"q-01","method":"I4","status":"supported","elapsed_ms":18.4}
```

Record one mutually exclusive status for the method's outcome:

- `reference_unavailable` — reference crop or support could not be obtained.
- `candidate_missing` — the frozen query contains no candidate IDs.
- `candidate_unavailable` — a candidate exists but its crop or support is unavailable.
- `insufficient_evidence` — available input does not meet the method's evidence threshold.
- `ambiguous` — available input does not resolve competing candidate options.
- `supported` — the method produced sufficient evidence to select a candidate.

A recorded decision must agree with the status. Supported corresponds to a
non-null candidate selection and all other statuses correspond to explicit
abstention. Candidate status must agree with the manifest. Unknown method
records, duplicate evidence, and inconsistent statuses are rejected.
Elapsed time is a finite nonnegative number in milliseconds, or null when
unmeasured. Use the same timing boundary for every method.

When labels are unavailable, omit `--labels` and supply `--evidence` to obtain
a diagnostic report:

```sh
python -m venom_module_cooperation_lab.perception.identity \
  --queries queries.jsonl --decisions decisions.jsonl --evidence evidence.jsonl \
  --methods I0 I4
```

The report exposes `observability.overall` and `observability.sessions`, with
status counts, missing evidence records, missing decision records, selections,
abstentions, and timing summary (count, median, nearest-rank p95 and maximum)
per method. Timing gaps include missing records and null elapsed times.
Complete means all decision and evidence rows are present. Timing completeness
is reported separately. An empty timing sample has null statistics.

A diagnostic report marks `physical_identity_truth_available: false` and
exposes no correctness or recovery metrics. Status supported is method-reported
support, not a confirmed physical identity. Supplying independent labels as
well enables the existing paired identity report alongside observability and
sets `physical_identity_truth_available: true`, indicating the label input
was supplied and passed schema and coverage checks. Physical label provenance
must still be verified independently.

## V10 paired region study

A shared field of view and enough native keypoints do not establish that the
same visible object surface is present in both cameras. The V10 study compares
I4 with detector regions and with independently annotated regions of the same
images. The observer may use a fixed camera or another robot. The study also
records whether a local planar calibration is available or only proposed.

Freeze the source configuration, development and test split, and reference
instances before the study. For each cross-view acquisition select one
reference and freeze the union of candidate IDs across both annotation methods.
The candidate IDs describe regions in the candidate *view*, without revealing
which candidate is the reference instance. Record the detector region and
manual region separately for each ID. A candidate may have a region in only
one method. Annotate each view independently, without using identity labels or
method scores to select or change regions. Ground truth comes from a separate
physical record and establishes whether the instance was visible in both views.
It is not supplied to either method. Use the same feature computation, geometry
thresholds and selection logic for both methods. Evaluate the same frozen
queries, including wrong-instance alternatives, absent targets, ambiguous
targets, and missed detections.

The V10 evaluator below accepts strict V1 JSON Lines files and performs no
image processing, hardware calls or model calls. All coordinates are normalized
to each source frame as [left, top, right, bottom] in [0,1] with positive area.
Each origin ID identifies a particular source capture, not a camera or a
tracked object. Source IDs must differ, while session IDs group repeated
measurements in the same capture session.

An example query record in queries.jsonl (written as one line):

~~~json
{"version":1,"query_id":"q-01","session_id":"s-01","split":"test","reference_origin_id":"r-frame-01","candidate_origin_id":"x-frame-01","reference_source":"rider","candidate_source":"xiaomi","data_kind":"physical","reference_detector_roi":[0.1,0.2,0.4,0.6],"reference_manual_roi":[0.13,0.25,0.38,0.57],"candidates":[{"candidate_id":"c-01","detector_roi":[0.2,0.2,0.5,0.5],"manual_roi":[0.22,0.22,0.47,0.46]}],"annotation_provenance":"independent_manual","annotation_id":"roi-session-01","calibration_state":"unavailable","calibration_id":null}
~~~

Set data_kind to physical for actual acquisitions, synthetic for generated
images. annotation_provenance is independent_manual, synthetic, automatic, or
unavailable. The annotation ID references an external annotation record and
is null exactly when annotations are unavailable. With unavailable provenance
all manual ROIs must be null. A synthetic query cannot assert independent
physical annotation provenance.

calibration_state is independently_validated for a separate, accepted calibration
record, proposed for an automatic/unverified candidate, and unavailable if no
record exists. In the first two cases a calibration ID is required. Calibration
metadata provides a diagnostic context and does not establish physical truth or
qualify a manual ROI from a projection. The paired manual region comparison does
not require a planar calibration. A calibrated surface and its validity area
must be established separately before using a projection for physical inference.

Example decisions.jsonl records:

~~~json
{"version":1,"query_id":"q-01","method":"detector","candidate_id":null,"status":"insufficient_evidence","elapsed_ms":12.3}
{"version":1,"query_id":"q-01","method":"manual","candidate_id":"c-01","status":"supported","elapsed_ms":16.8}
~~~

Both methods must produce a decision for every query; an absent decision is
an input error. A supported status selects only a candidate with that method's
ROI. All other statuses require explicit abstention, using the same evidence
status values as V09. A method without a reference region must abstain with
reference_unavailable. When the method has a usable reference and there are no
frozen candidate IDs, use candidate_missing. If candidates exist but this method
has no available candidate regions, use candidate_unavailable. A failed
reference enrollment may be reported as reference_unavailable even when a
reference region was supplied. Elapsed time is finite and nonnegative or null,
measured consistently between methods.

An example labels.jsonl record:

~~~json
{"version":1,"query_id":"q-01","provenance":"independent_physical","label_id":"ground-truth-01","reference_instance_id":"instance-27","truth":"present","target_candidate_id":"c-01","reference_visibility":"visible","target_visibility":"visible"}
~~~

Label provenance is independent_physical, synthetic, or automatic. Include
labels for all queries in the label file or omit the label file altogether.
The physical label ID references the independent ground truth and the reference
instance ID identifies the same physical instance across recordings. A present
label requires both views to be visible, with a target ID when the instance has
an annotated candidate. Null target IDs are valid for present but completely
missed targets. An absent label requires a visible reference and a target that
is not visible. An ambiguous label does not justify a target selection, and
its visibility values may be visible, not_visible, or unknown. Neither absent
nor ambiguous labels may name a target candidate. Independent physical labels
are invalid for synthetic queries.

For qualification submit development and test records together so the evaluator
checks that session IDs, both capture origin IDs, and labeled reference instance
IDs are disjoint between splits. IDs must be stable, unique for their intended
entities, and assigned independently of the method results. This check compares
IDs and cannot prove that a mislabeled physical instance, capture, or calibration
is independent. Archive the independent evidence behind provenance IDs and
freeze test labels separately before opening them for scoring. If test or
development was performed in another manifest, combine the records for the
leakage check. Unlabeled runs are diagnostic only and cannot check object IDs.
An automatic geometric proposal cannot stand in for a manual annotation or label.

Run from the module root, with the same trusted evidence directory constraints
as the original identity evaluator:

~~~sh
python -m venom_module_cooperation_lab.perception.paired_roi \
  --root /path/to/evidence --queries /path/to/evidence/queries.jsonl \
  --decisions /path/to/evidence/decisions.jsonl
~~~

Add --labels /path/to/evidence/labels.jsonl for independent scoring. Malformed
or incomplete files return exit status 2 and a generic message.

The report separates splits and sessions. Diagnostics always include method
status, presence of reference and candidate ROIs, elapsed timing and annotation,
calibration, and label provenance. At each split and session, source_directions
lists reference_source, candidate_source and queries as separate fields,
ordered by the two source IDs, so reversed directions and distinct source IDs
remain identifiable. The physical result remains null when there
is no independent physical truth. Synthetic label results appear under
synthetic_controls, including controls derived from transformed real pictures.
Automatic labels count as provenance only. Neither synthetic nor automatic
labels contribute physical correctness. The physical result describes the
independently labeled subset and the diagnostic counts identify remaining
records. It reports recovered present targets, wrong or unjustified selections,
abstentions, visibility, candidate opportunities, and paired gain. Abstention
with independently present target and method-specific reference and target ROIs
is counted as unnecessary; absence, ambiguity and missing ROI opportunities
are counted as necessary. The denominator for recovery and paired gain is all
independently present, visible queries, including extraction failures. Precision
uses all selections, including wrong and unjustified ones.

The qualification result applies only to physical TEST. Formal qualification
requires the physical DEV scope to be included, with independent labels for all
its physical queries so reference-instance isolation can be checked. All
physical TEST queries must have independent labels and independent manual
annotation provenance. At least 36 independently present queries in at least three sessions
must be included, with independent absent and ambiguous controls. The manual
ROI method must recover at least 70% of present targets, gain at least 15
percentage points against the detector ROI method after subtracting losses, and
make zero wrong or unjustified selections across all independent physical test
labels. These are identity-study gates only. Optical timing, surface calibration
and F1/W1 physical acceptance still require separate evidence before F2.

## V11 bounded automatic region study

The offline evaluator keeps the V10 ROI query and label contracts intact and
adds a third method: detector (I4), automatic (I5 bounded region search), and
manual (I4 with an independent oracle region). All three methods must supply
exactly one decision for each query in the same manifest. A physical manual
decision requires independent_manual annotations. A synthetic manual decision
requires synthetic annotations. When no such annotation exists, include a
manual reference_unavailable decision with no candidate ID. Automatic region
proposals cannot serve as oracle regions. Synthetic annotations and synthetic
truth are invalid for physical queries in V11.

The automatic decision has the same version, query_id, candidate_id, status,
and elapsed_ms fields as V10, with method set to automatic. Include exactly
three additional fields:

~~~json
{"version":1,"query_id":"q1","method":"automatic","candidate_id":"c1","status":"supported","elapsed_ms":14.2,"planned_hypotheses":25,"attempted_hypotheses":25,"search_complete":true}
~~~

Detector and manual rows retain their V10 schema. Only automatic rows may
include the additional fields. Hypotheses are counted before descriptor
extraction. The number attempted cannot exceed the number planned or the hard
limit of 100 per query and 25 per available detector-based candidate. The
automatic method can only select a candidate in the original manifest with a
detector ROI. A complete search covers the whole candidate cohort, with at
most four candidates, at least as many attempted hypotheses as candidates, and
all planned hypotheses attempted. The aggregate counts cannot independently
prove that every candidate was evaluated; keep the per-candidate search evidence
from the producer. A supported decision, ambiguous rejection,
or insufficient-evidence rejection requires a complete nonempty search.
Reference unavailability, missing candidates, unavailable hypotheses, a
budget rejection or an unresolved competitor require an incomplete search
and no selected candidate. Record missing reference and empty-candidate
searches with zero planned and attempted hypotheses.

Run the new evaluator independently of V10:

~~~sh
python -m venom_module_cooperation_lab.perception.bounded_roi \
  --root /path/to/evidence --queries /path/to/evidence/queries.jsonl \
  --decisions /path/to/evidence/decisions.jsonl
~~~

Optional --labels loads the V10 label schema. The same trusted path and split
isolation rules apply. Standard output contains JSON, while invalid inputs
return status 2. The report has independent physical scores, synthetic
controls and unlabelled diagnostics for each split, session and ordered
pair of sources. The diagnostics identify automatic region search provenance,
count planned, attempted, complete and incomplete work by evidence status, and
summarize the
paired elapsed-time difference on records with both timings. Manual oracle
availability is reported explicitly. Physical and synthetic scores include
the same-cohort gains, losses and net gain versus detector for both I5 and
manual I4, plus wrong and unjustified selections, visibility and denominators.
Unlabelled records, including automatic labels, cannot supply correctness
or false-selection estimates. Label visibility diagnostics preserve provenance
and mark missing labels unknown.

Physical qualification uses the V10 minimum sample counts and quality gates
for automatic I5 versus detector I4. DEV and TEST physical truth must be
independently labelled and the session, capture-origin and reference-instance
IDs disjoint. TEST must contain at least 36 independently present queries
across at least three sessions, at least 18 absent or ambiguous controls with
both control types, at least 70%
recovery, at least 15 percentage points net paired gain, and zero false
selections. Independent oracle regions are optional for the automatic-method
qualification because independent identity labels provide its outcome
ground truth. No physical qualification can result from synthetic controls,
unlabelled camera captures, or automatic annotations alone.

## V12 foreground and background control study

The V12 evaluator retains the V11 detector (I4), automatic bounded region (I5)
and manual I4 decision files. Add an I6 foreground file with exactly one
record per query. All four decisions use the same frozen candidate IDs. The
optional manifest field control_stratum is an experiment-assigned name
(default standard) for reporting groups such as
shared_background_different_object, shared_background_same_object,
changed_background_same_object, flat_foreground and over_limit. The name
does not assign ground truth. Only validated input labels determine correctness.

Each I6 record includes the original decision fields, a producer reason,
reference mask mode and source, bounded search accounting, and candidate
diagnostics. Example for one candidate:

~~~json
{"version":1,"query_id":"q1","method":"foreground","candidate_id":"c1","status":"supported","elapsed_ms":20.1,"reason":"single_supported_candidate","planned_hypotheses":50,"attempted_hypotheses":50,"search_complete":true,"reference_mask_mode":"provided_mask","reference_mask_source":"estimated_grabcut","candidates":[{"candidate_id":"c1","status":"proposal_supported","reason":"single_supported_region","mask_mode":"provided_mask","mask_source":"estimated_grabcut","foreground":{"status":"proposal_supported","planned_hypotheses":25,"attempted_hypotheses":25},"background":{"status":"abstain","planned_hypotheses":25,"attempted_hypotheses":25}}]}
~~~

Mask modes are provided_mask, bbox_proxy and unavailable. Provided masks carry
a source (semantic_segformer, estimated_grabcut, generator_oracle or
independent_manual); the other modes use the corresponding source. Primary
I6 rejects oracle sources. A bbox proxy may produce diagnostics, but a
selected candidate requires a provided reference mask, a uniquely supported
candidate with a provided mask, and foreground-channel support. Ambiguous or
unavailable competitors block selection. Candidate and channel statuses are
proposal_supported, ambiguous, abstain and unavailable. Each channel permits
at most 25 attempts, with at most four candidates and 200 attempts per query
across both channels. All attempted work must be represented by candidate
channel counts. A complete search requires a nonempty, fully evaluated
original detector cohort and attempted work equal to planned work.
Incomplete searches cannot select a candidate. An optional nonnegative
margin contains a producer-reported margin when available; the evaluator
does not infer one from a decision or treat missing values as zero.

To study supplied exact masks separately, pass --oracle with a second
foreground file. It must cover the same queries and use the same row schema.
Generator oracle masks require synthetic annotation provenance; independent
manual masks require independent manual physical annotations. An unavailable
oracle record contains no candidate mask diagnostics. Oracle metrics appear
under foreground_oracle and cannot enter primary I6 qualification.

~~~sh
python -m venom_module_cooperation_lab.perception.foreground_roi \
  --root /path/to/evidence --queries /path/to/evidence/queries.jsonl \
  --decisions /path/to/evidence/decisions.jsonl \
  --foreground /path/to/evidence/foreground_decisions.jsonl \
  --labels /path/to/evidence/labels.jsonl \
  --oracle /path/to/evidence/oracle_decisions.jsonl
~~~

Both --labels and --oracle are optional. The output separates independently
labelled physical results, synthetic controls and unlabelled diagnostics in
each split, session, source direction and control stratum. Alongside V11
scores, paired comparisons against I4 and I5 report gained and lost
positives, net gain and false selections added or removed. Cost diagnostics
count foreground and background work separately, complete and incomplete
searches, mask modes and sources, decision reasons, available margins and
paired elapsed-time differences to I5. Physical qualification applies the
existing V11 minimum evidence and accuracy gates to primary I6 against I4.
Synthetic and oracle performance cannot qualify physical identity or F2.
The evaluator requires metadata only. It does not load masks, feature
vectors or camera images.

## V13 instance masks and selective refinement

The V13 evaluator compares detector-conditioned mask estimation methods on the
same query/candidate cohort. Inputs use the V12 ForegroundQuery manifest and
independent ROILabel records, with one new decision record per query and method.
Generated queries require a synthetic label and these five methods:

- baseline — V12 GrabCut for generated data or SegFormer for physical data.
- cheap — bounded local instance mask estimation.
- refined — the independently evaluated bounded refinement stage.
- selective — the frozen policy's chosen cheap or refined stage.
- oracle — exact generated mask, diagnostic only.

Physical queries require the first four methods. Oracle evidence is unavailable
for these queries. Only independent physical labels can contribute to physical
identity scores and qualification. Generated masks and scores are kept separate.

Example of a cheap decision with one candidate:

~~~json
{"version":1,"query_id":"q1","method":"cheap","candidate_id":"c1","status":"supported","elapsed_ms":12.5,"refined_invoked":false,"regions":[{"candidate_id":null,"mask_source":"instance_cheap","iou":0.8,"retained_true":20,"retained_false":2,"truth_supported":25},{"candidate_id":"c1","mask_source":"instance_cheap","iou":0.9,"retained_true":24,"retained_false":1,"truth_supported":26}]}
~~~

Each decision covers the reference (null region candidate_id) and every
manifested candidate exactly once. Use mask_source=unavailable with null IoU,
retained_true, retained_false and optional truth_supported when the region has
no available mask. Available generated regions require IoU and true/false
retained feature counts. The optional truth_supported gives the number of
features supported by the exact independent mask, with the same SIFT support
rule. It must agree between methods for the same query region. Physical regions
carry availability/source metadata, with all quality measures null.

The comparison applies the bounded stage to eligible cohorts with an available
reference and one to four available detector candidates. The selective policy
starts with the cheap result, invokes refinement on an eligible cohort if cheap
abstains, then uses the complete refined result. With refinement, the selective
elapsed cost is the sum of cheap and refined stage costs. Without it, the
selective decision and cost are identical to cheap. A no-work refined comparison
copies cheap with refined_invoked=false. Selections require all competing
regions to have available masks. Generator-oracle masks cannot enter the
primary methods or physical studies.

~~~
python -m venom_module_cooperation_lab.perception.mask_study \
  --root /path/to/evidence --queries /path/to/evidence/roi_queries.jsonl \
  --decisions /path/to/evidence/mask_decisions.jsonl \
  --labels /path/to/evidence/roi_labels.jsonl
~~~

For unlabelled physical evidence omit --labels. The strict loader rejects
inconsistent fields, unknown or repeated records, mismatched source, scope,
stage/decision/cost and label provenance, and split leakage. It consumes only
aggregate metadata, so the evaluator cannot independently verify segmentation
correctness or the truth behind a producer's feature counts.

The report separates synthetic and independent physical identity outcomes by
split and control stratum. It includes refined invocation rates, p50/p95
elapsed costs and paired deltas to V12 and the always-refined comparison.
mean_iou_available is conditional on supplied masks. The availability-adjusted
mean_iou_all_detector_regions uses every manifested synthetic detector region,
counting an unavailable mask as zero. feature_recall_conditional uses regions
with a supplied truth-support denominator. feature_recall_known_truth_regions
also counts a missing mask as zero retained support when another method records
the independent denominator for that region. known_truth_regions and
known_truth_supported describe that denominator scope. Physical quality scores
remain null. The existing physical identity qualification gates compare
selective against V12 baseline only, requiring independently labelled physical
DEV/TEST, sufficient independent controls, recovery and improvement, and zero
false selections. Neither synthetic controls nor oracle outcomes can qualify F2.

## V14 independent bbox-prompted instance masks

The V14 evaluator studies independent pretrained instance segmentation on the
same detector cohort. It accepts V12 ForegroundQuery and ROILabel records with
one PromptedDecision per query and method.

- baseline — bounded V13 cheap instance estimator.
- prompted — independently evaluated bbox-prompted model on each bounded query.
- selective — baseline followed by the frozen corroboration/recovery policy.
- oracle — exact generated mask, diagnostic only on synthetic queries.

A bounded query has a reference detector ROI and one to four manifested
candidates, each with a detector ROI. The producer separately enforces pixel
limits and reports actual model work. The evaluator can check normalized
metadata availability and cohort size only. Every manifested region is included
once per method, including unavailable regions (null metrics). For an unbounded
query the baseline, prompted and selective results are identical, including cost,
with unavailable masks and no prompted invocation. The oracle also cannot
produce masks outside the bounded cohort.

For each bounded query the comparison requests the prompted stage. Selective
requests it if baseline supports a candidate, or if baseline reports
reference_unavailable or candidate_unavailable and the cohort has at most two
candidates. All other results are retained unchanged. A baseline support is
retained only when both stages support the same candidate. Conflicting supported
IDs cause ambiguous abstention; any prompted abstention after baseline support
causes insufficient_evidence. After baseline abstention that triggers the
prompted stage, the selective decision is the prompted result. Where invoked,
selective uses the prompted regions and pays both stage costs.

Example independent model decision on generated data:

~~~json
{"version":1,"query_id":"q1","method":"prompted","candidate_id":"c1","status":"supported","elapsed_ms":125.0,"prompted_invoked":true,"regions":[{"candidate_id":null,"mask_source":"instance_prompted","iou":0.8,"retained_true":20,"retained_false":2,"truth_supported":25},{"candidate_id":"c1","mask_source":"instance_prompted","iou":0.9,"retained_true":24,"retained_false":1,"truth_supported":26}]}
~~~

Allowed sources are instance_cheap, instance_prompted, generator_oracle and
unavailable. The estimator identities and actual model calls belong to separate
producer diagnostics. prompted_invoked records a stage request, including a
request that cannot perform inference. It is not a measured model call count.
The evaluator validates the complete compared cohort and policy outcomes with
no oracle input to decision reconstruction. It checks matching synthetic
truth-support denominators and zero-adjusted IoU, without loading masks or frames.

~~~
python -m venom_module_cooperation_lab.perception.prompted_study \
  --root /path/to/evidence --queries /path/to/evidence/roi_queries.jsonl \
  --decisions /path/to/evidence/mask_decisions.jsonl \
  --labels /path/to/evidence/roi_labels.jsonl
~~~

For unlabelled physical evidence omit --labels. The report retains V13's
conditional and cohort-adjusted quality metrics, paired identity outcomes and
elapsed-cost summaries. prompted_invocation_comparison reports per-split stage
requests saved by the selective policy and the reduction relative to the
always-prompted comparison. Its physical qualification uses the unchanged
independent-label, recovery, paired improvement and zero false selection gates,
with the V13 cheap baseline as comparator. Synthetic labels and model-generated
physical annotations do not contribute to physical qualification.

## V15 paired local contrast and context veto

The V15 evaluator uses the same ForegroundQuery and ROILabel records, with a
flat ContrastiveDecision for each method and query on the frozen detector
cohort.

- baseline — V14 bounded cheap method.
- local — cross-view local evidence without the context veto.
- contrastive — the same local selection after a context-only veto.
- oracle — the new method using exact generated masks, on synthetic data only.

A contrastive decision may retain the local candidate or abstain. A context
veto cannot select a different candidate or promote an unsupported local
decision. All methods abstain when the detector cohort is outside V14's
reference and candidate bounds. The metadata evaluator checks the available
regions and the full cohort of decisions. The producer owns the evidence
construction, pixel bounds and method execution.

Example decision row:

~~~json
{"version":1,"query_id":"q1","method":"contrastive","candidate_id":null,"status":"insufficient_evidence","elapsed_ms":125.0}
~~~

All three primary methods are required for every query. Synthetic queries
also require an oracle row and synthetic truth labels. Duplicate and
out-of-manifest rows are invalid. No capture origin, session or labelled
reference instance can be shared across DEV and TEST.

~~~
python -m venom_module_cooperation_lab.perception.contrastive_study \
  --root /path/to/evidence --queries /path/to/evidence/roi_queries.jsonl \
  --decisions /path/to/evidence/contrastive_decisions.jsonl \
  --labels /path/to/evidence/roi_labels.jsonl \
  --output /path/to/evidence/contrastive_report.json
~~~

Omit --labels for unlabelled physical evidence and --output to write the
report to stdout. An explicit output creates a new file beneath the working
directory or trusted evidence root, preserving existing artifacts. Per split
and control stratum, the report provides
selections, abstentions, all evidence statuses, p50/p95 costs and paired
cost differences. The context-veto comparison counts retained and vetoed
local selections, changed statuses and paired costs relative to the local
method. Synthetic and independently labelled physical outcomes include
correct recovery, false selections, abstentions and paired gains/losses
relative to the baseline. The context-veto outcome breakdown counts correct
and false local selections it suppresses. Unlabelled or automatically
labelled physical records produce observability and timing only. Neither
synthetic outcomes nor unlabelled physical evidence establishes physical
identity qualification.

## V16 bounded mask recovery and adaptive context veto

The V16 recovery study retains the V15 query manifest and labels. It evaluates
four method decisions per synthetic query and three per physical query.

- baseline — V15 local decision with original masks.
- recovered — the same local matcher after bounded mask recovery.
- adaptive — the recovered proposal with selective context evaluation.
- oracle — exact generated masks and selective context, synthetic only.

Each decision carries the V15 query and status fields plus integer
recovery_attempts and mask_recovered counts and a boolean context_evaluated
flag.

~~~json
{"version":1,"query_id":"q1","method":"adaptive","candidate_id":null,"status":"insufficient_evidence","elapsed_ms":125.0,"recovery_attempts":2,"mask_recovered":1,"context_evaluated":true}
~~~

Recovery runs only on complete detector cohorts (one reference and one to
four candidates). At most one recovery attempt per detector region is
counted, with a maximum of five per query. Recovered mask counts cannot
exceed the attempts. Baseline and oracle have zero recovery attempts and
recovered masks. The recovered and adaptive rows must agree on mask counts.
Baseline and recovered have context_evaluated=false. Adaptive evaluates
context exactly when recovered selects a candidate and may retain that
candidate or abstain. A supported oracle also requires context evaluation.
An oracle abstention may represent a veto or unavailable local evidence.

~~~sh
python -m venom_module_cooperation_lab.perception.recovery_study \
  --root /path/to/evidence --queries /path/to/evidence/roi_queries.jsonl \
  --decisions /path/to/evidence/recovery_decisions.jsonl \
  --labels /path/to/evidence/roi_labels.jsonl \
  --output /path/to/evidence/recovery_report.json
~~~

As in V15, output without --output goes to stdout, and an explicit path
creates a new file under the trusted evidence root or working directory.
Per split, control stratum and method, the report adds recovery attempt,
recovered mask, recovery query and context evaluation counts, together
with the recovered mask fraction of attempts. Timings and identity gains
are paired against the V15 local baseline. The context-veto comparison
measures retained and suppressed recovered selections, paired elapsed
time relative to recovered, and correct and false selections suppressed
when independently labelled. Unlabelled physical evidence and automatic
annotations yield observability and timings. Synthetic controls retain
their separate generated truth and do not establish physical identity.

## V17 budgeted mask fallback and selective full-context veto

The V17 study uses the same detector query manifest and independent label
contract. It measures five paired synthetic methods, with four on physical
metadata: `baseline` (V15 local cheap masks), `full_veto` (V15 context veto),
`candidate_local` (bounded mask fallback and local evidence), `candidate`
(the same local method and a full-context veto only on a unique proposal),
and `oracle` (synthetic truth masks only). Runtime research remains offline.

Each decision records `fallback_attempts`, `fallback_region_ids`,
`mask_recovered` (accepted fallback masks), and `context_evaluated`. The
region IDs identify each attempt, with JSON `null` identifying the reference.
A query has at most one fallback attempt per available detector region,
with at most five total. The candidate methods must report the same fallback
region IDs and mask counts. The candidate must evaluate
context only on a supported local proposal; both veto methods may retain or
reject a local selection. Each receives the same query and candidate IDs.
The full-veto comparator may inspect context before producing a local proposal
and must evaluate context whenever baseline supports a proposal.
Physical outcomes are scored only when independent physical labels are supplied.

```bash
python -m venom_module_cooperation_lab.perception.budgeted_study \
  --root /trusted --queries /trusted/queries.jsonl --decisions /trusted/decisions.jsonl \
  --labels /trusted/labels.jsonl --output /trusted/report.json
```

The report includes paired gains, losses, false selections, stage counts,
latency, veto outcomes, and control strata. The evaluator does not access
images, cameras, model weights, or the Vision implementation.

## V18 adaptive mask recovery with paired V17 comparators

The offline adaptive-mask study freezes the V17 detector cohort and identity
label contract. It requires five paired method decisions per generated query
and four per physical query.

| Method | Mask and identity evidence |
| --- | --- |
| `v17_local` | V17 mask preparation (including its original bounded fallback) and local matching |
| `v17_selective` | The paired V17 local proposal and selective context veto |
| `v18_local` | V17 preparation followed by at most one adaptive attempt on each V17-unavailable region, then local matching |
| `v18_selective` | The paired V18 local proposal and selective context veto |
| `oracle` | Generator truth masks and selective context, synthetic only |

The existing V17 schema remains supported by its evaluator. The V18 decision
schema adds `recovered_region_ids` and the bounded `regions` trace. Each region
records the original detector candidate ID (JSON null for the reference),
mask status (`estimated`, `ambiguous`, or `unavailable`), its
`fallback_attempted` flag and `fallback_work_pixels`, a SHA-256 digest of
the accepted binary mask including its shape, `truth_available`, and `iou`.
A region must report IoU for an estimate with generator truth, including
a value of zero when the estimate has no overlap with truth. Other estimates
and unavailable or ambiguous masks have null IoU.

All methods share the query and detector region IDs. Early detector stops
have empty traces and agree across methods. A processed query has one
reference and one to four detector candidates with at most five attempts in
each method. Attempted and recovered region IDs and counts are validated
against the traces. Each attempt has positive counted work of at most
384 × 384 pixels. V17 counts its original mask fallback, while V18 reports
only the additional adaptive attempt. The paired total runtime includes
both stages for V18. Estimated and ambiguous V17 masks retain the same
status, digest and IoU, without an additional adaptive attempt. Local and
selective methods share their mask traces exactly. Selective methods
evaluate context only on a unique supported local candidate and may
keep or veto that candidate.

```bash
python -m venom_module_cooperation_lab.perception.adaptive_mask_study \
  --root /trusted --queries /trusted/roi_queries.jsonl \
  --decisions /trusted/decisions.jsonl --labels /trusted/roi_labels.jsonl \
  --output /trusted/adaptive_mask_report.json
```

Per split and control stratum, the paired report includes recovery rates,
identity gains and losses against the corresponding V17 comparator,
introduced and removed false selections by query ID, context vetoes and
latency. The mask-quality report includes available mask coverage,
fallback work, IoU count, median, 95th percentile, maximum and mean for
measured estimates. It also reports precision for measured masks with
IoU ≥ 0.5 and coverage among all truth-bearing regions. The
`adaptive_recovery` section isolates previously unavailable V17 regions.
Its qualifying recovery coverage divides newly qualifying masks by all
truth-bearing previously unavailable regions, while attempted coverage
uses only the attempted truth-bearing regions. Newly accepted-mask
precision uses the truth-bearing accepted masks as denominator.
The report counts accepted masks with unknown truth separately. For
physical evidence, mask IoU and qualifying metrics remain null. Physical
identity outcomes require independent labels.

This evaluator validates mask lineage and reported measurements from
offline metadata, without access to camera streams, source masks, model
weights or Vision internals. Generator truth and reported IoU are scoped
to synthetic controls. Omit labels for unlabelled physical evidence and
output for stdout.

## V19 contour recovery and cross-view mask stability

The offline V19 study reuses the V18 detector cohort and identity label
contract. Each synthetic query has five paired decisions: `v18_local`,
`v18_selective`, `v19_local`, `v19_selective`, and `oracle`. Physical
queries omit the oracle. The V18 methods count only their adaptive attempts.
The V19 methods count only their contour attempts, with one additional attempt
per V18-unavailable region (at most five per query, at most 384 × 384 work
pixels per attempt). V18 estimates and ambiguous regions preserve their
status, digest and IoU in V19. Both V19 decision variants share their mask
traces. Unchanged mask digests preserve the local and selective selections.
V19 paired runtime includes earlier stages, and the selective V19 method
includes the V19 shape comparison. V18 shape comparison is a separate
offline diagnostic.

The `stability_pairs.jsonl` trace contains one row per reference/candidate
pair processed by all methods, with no rows for an early detector stop.
Each row contains `version` (1), `query_id`, `candidate_id`, `truth`,
`v18_status`, `v18_score`, `v19_status`, `v19_score`,
`reference_contour_stability`, `candidate_contour_stability`,
`context_supported` and `veto_applied`. Scores range from zero to one.
Pair status is `consistent` at score ≥ 0.65, `inconsistent` for a lower
score and `unavailable` for a null score. Both estimates are required for
pair comparison. Identical comparable reference and candidate masks have
score one. When the paired V18/V19 mask digests are unchanged, the comparison
must be identical. Contour stability is reported only for an additional contour
attempt, and an accepted contour requires perturbation agreement ≥ 0.72.
Reference stability is identical in each pair belonging to its query.

Full context can retain or reject only the unique local proposal. Shape
consistency adds a conservative veto only to a full-context-supported new
candidate differing from the V18 selective selection, and only when its
V19 pair is explicitly inconsistent, resulting in insufficient evidence.
A consistent or unavailable comparison
cannot promote a candidate, and cannot override a context veto.

Synthetic `truth` is `same` for the independently declared present target and
`different` for its other candidates. For an absent target all candidate
pairs are `different`; ambiguous identity labels and present labels without
an evaluable target have `ambiguous` pair truth. Physical pairs have null
truth. Pair truth does not come from the compared masks.

```bash
python -m venom_module_cooperation_lab.perception.contour_mask_study \
  --root /trusted --queries /trusted/roi_queries.jsonl \
  --decisions /trusted/decisions.jsonl --stability-pairs /trusted/stability_pairs.jsonl \
  --labels /trusted/roi_labels.jsonl --output /trusted/contour_mask_report.json
```

The report presents all results by split and control stratum. Contour
recovery measures estimates with IoU ≥ 0.5 against all truth-bearing V18
unavailable regions (coverage), attempted truth-bearing regions (attempted
coverage) and accepted truth-bearing estimates (precision). Contour
perturbation stability counts each region with a measured stability score
once, including a reference shared by multiple candidate pairs. All contour
attempts are counted separately in `contour_recovery.contour_attempts`.
Pair availability divides
comparable pairs by all pairs in its truth group. Consistency among
comparable pairs uses only available comparisons as denominator, with a
separate consistency rate among all pairs. False consistency uses different-
identity pairs, with separate all-pair and comparable-pair denominators.
The report counts newly comparable, newly consistent and lost consistent
pairs and compares scores only where both methods produce them. Truth-based
shape agreement excludes ambiguous and unknown truth. Identity gains,
false selections, context vetoes and timings remain separately reported.

For unlabelled physical evidence, omit `--labels`. Its mask IoU, qualified
recovery, truth-based cross-view consistency and identity accuracy remain
null. Mask lineage, coverage, work, latency and all-pair shape comparisons
remain useful physical diagnostics. The evaluator validates offline traces
without camera, image, model or Vision implementation access. Synthetic
shape agreement describes the generated control conditions and cannot
independently establish physical identity.

## V20 partial silhouettes and foreground evidence

The V20 offline evaluator compares `v19_local`, `v19_selective`,
`v20_local`, `v20_selective` and the synthetic oracle on an equal detector
cohort. Physical evidence omits the oracle. V20 records only its additional
partial recovery attempts, at most one per previously unavailable region
and 384 × 384 work pixels per attempt. V19 estimated and ambiguous masks
retain their status, digest and IoU. Local and selective decisions share
their method's mask trace. V20 records `native_min_side` in native pixels
before rescaling. A known V19 native side must agree with V20; absent
V19 metadata can be supplemented by V20. An attempted partial recovery
requires at least 24 native pixels per side. Accepted partial masks require perturbation
agreement ≥ 0.72.

Pair truth follows the independent identity labels under the V19
contract. Each `stability_pairs.jsonl` row records version 1, query and
candidate IDs, `truth`, `v19_status`, `v19_score`, `v20_status`,
`v20_shape_score`, `v20_appearance_score`, `v20_partial`,
`v20_reason`, `reference_partial_stability`,
`candidate_partial_stability`, `local_supported`, `context_supported`,
`baseline_preserved` and `veto_applied`. Both V20 scores are in [0, 1]
or both absent. Invalid and missing regions have absent scores and
unavailable status. Appearance conflict (< 0.35) and complete-mask
shape conflict (< 0.40) are inconsistent, in that priority order.
Weak foreground evidence is unavailable. Informative foreground with
appearance ≥ 0.65 and shape ≥ 0.60 for border-touching partial masks
or ≥ 0.65 for complete masks is consistent. Other pairs are unavailable.

The selective decision preserves any accepted V19 identity. For a new
identity it requires unique V20 local support, full-context support and
a consistent V20 pair. An inconsistent or unavailable comparison
vetoes a new full-context-supported candidate. Comparison alone cannot
promote an identity. The report counts retained V19 identity decisions,
including conflicts with any new local, context or pair evidence.

The `stability_costs.jsonl` trace has one row for each processed query
with `query_id`, `pairs`, `v19_charged_ms` and `v20_charged_ms`.
The actual comparison work is included in the respective selective
decision latency. V20 selective latency also includes the prior decision
work needed for preservation.

```bash
python -m venom_module_cooperation_lab.perception.partial_evidence_study \
  --root /trusted --queries /trusted/roi_queries.jsonl \
  --decisions /trusted/decisions.jsonl --stability-pairs /trusted/stability_pairs.jsonl \
  --stability-costs /trusted/stability_costs.jsonl --labels /trusted/roi_labels.jsonl \
  --output /trusted/partial_evidence_report.json
```

Reports include diagnostics for each split and its control strata. Native
ROI recovery isolates previously unavailable regions into unknown,
below 24, 24–47 and at least 48 pixel minimum-side groups. Its qualifying
coverage divides accepted masks with IoU ≥ 0.5 by all eligible truth-
bearing regions, and precision divides qualifying masks by all accepted
truth-bearing masks. Partial perturbation agreement counts each measured
region once. Pair availability uses explicitly consistent or inconsistent
pairs, including weak and inconclusive scored pairs in the unavailable
count. True consistency and false consistency both report all-pair and
available-pair denominators. Paired comparisons report gains and losses
of comparability and consistency separately for same and different identities.
The observed partial diagnostic is the border-touching status of the
compared masks; fixture partial visibility is defined independently by
the control stratum. Labelled outcomes and measured timing are reported
separately. For physical data without independent labels, omit
`--labels`; identity and cross-view truth metrics remain unknown, as
do mask IoU and qualifying recovery. These offline diagnostics cannot
establish physical identity by themselves.

## V21 spatial-detail evidence

The independent V21 offline evaluator loads the complete validated V20
query, decision, truth, pair and cost cohort. Supplementary
`spatial_pairs.jsonl` contains exactly one row for each processed V20
pair, with version 1, query and candidate IDs, matching pair truth,
`v21_status`, `v21_shape_score`, `v21_appearance_score`, `v21_partial`,
`v21_reason`, `v21_elapsed_ms`, `baseline_preserved` and `veto_applied`.
Comparison scores are bounded to [0, 1].

Invalid or missing regions and weak spatial evidence have absent scores
and unavailable status. The invalid-region receipt cannot assert
partial evidence. Overlap below 0.55 for complete or 0.45 for partial
regions has shape only and insufficient-spatial-overlap status reason.
With adequate overlap, appearance ≥ 0.76 is consistent unless competing
spatial alignments are ambiguous, which requires abstention.
Complete pairs with appearance ≤ 0.57 are inconsistent. Other pairs,
including weak partial alignment, are inconclusive and unavailable.

Exactly one `spatial_decisions.jsonl` row per query copies the V20
selective decision, with only method (`v21_selective`), final candidate,
status, and charged time permitted to change. Every accepted V20 ID
is preserved. A new accepted ID requires the unique V20 local candidate,
raw full-context support for that candidate and consistent V21
comparison. All masks, digests, status, native size, attempt and context
receipts must agree exactly with V20. Total selective elapsed time equals
the measured V20 selective time plus every supplementary comparison time.
An early detector stop receives no additional pair charge.

Fresh `v21_*` TEST and `dev-*` DEV fixture manifests require
`fixture_pair_conditions.jsonl` with version 1, query and candidate IDs,
`stratum`, `case`, `similar_different`, `identical_twin`,
`perspective_change`, `photometric_change`,
`reference_native_min_side`, `candidate_native_min_side`,
`reference_partial`, and `candidate_partial`. These independent fixture
metadata cover every manifest candidate, including candidates where no
comparison ran. Early stops are counted unavailable in fresh labelled
coverage, with processed pair counts reported separately. Similar
different pairs and identical twins must agree with the independent
identity labels. The evaluator reports perspective, photometric,
combined-change, twins, small-native ROI (24–47 px) and generator-true
partial cohorts separately.

An optional `oracle_spatial_pairs.jsonl` diagnostic covers the processed
fresh cohort on independently generated visible masks. Each row has
version, query and candidate IDs, truth, and the same status, shape,
appearance, partial, reason and elapsed-time fields for both V20 and
V21. Its comparisons and timings are reported separately from the
primary decisions and hypotheses.

```bash
python -m venom_module_cooperation_lab.perception.spatial_evidence_study \
  --root /trusted --queries /trusted/roi_queries.jsonl \
  --decisions /trusted/decisions.jsonl --stability-pairs /trusted/stability_pairs.jsonl \
  --stability-costs /trusted/stability_costs.jsonl --labels /trusted/roi_labels.jsonl \
  --spatial-decisions /trusted/spatial_decisions.jsonl \
  --spatial-pairs /trusted/spatial_pairs.jsonl \
  --fixture-pair-conditions /trusted/fixture_pair_conditions.jsonl \
  --oracle-spatial-pairs /trusted/oracle_spatial_pairs.jsonl \
  --output /trusted/spatial_evidence_report.json
```

H1 requires ≥20 comparable same and ≥20 comparable similar-different
pairs, ≥80% same consistency and ≤20% false consistency among comparable
similar-different pairs. H2 requires ≥10 percentage points same-pair
availability gain, ≥80% same consistency and ≥10 comparable same pairs
in the combined stratum. H3 requires ≥5 percentage points correct
selective ID gain across all fresh positives, no new false or lost
correct IDs, and validated retention and selection gates. Historical
H3 checks retention and false selections without the fresh gain gate.
For mixed cohorts, H3 applies the gain threshold on the fresh subset
and checks selection safety over every labelled query. Its report
includes the fresh gain counts alongside the overall counts.
The report checks H4 cost and mask traces per split, with p95 ≤2×
against the matched V20 decision cost. A pair of zero p95 costs satisfies
the inequality while its ratio remains undefined. Cross-run reproducibility and
other experimental limits require the study's separate audit.

Historical replay omits fixture and oracle diagnostic arguments. Physical
replay also omits labels. Without independent physical identity truth,
truth-based outcomes and rates remain null; status, abstention, mask
lineage, and measured cost remain observable. This evaluator is
offline and makes no live physical identity or handoff claim.

## I09 paired representation scoring on DEV

Run in the private evidence directory with the Lab installed. Keep all inputs
and the report out of Git. The command consumes offline predictions and never
loads weights, starts cameras, trains, promotes a profile or needs TEST files.

```sh
python -m venom_module_cooperation_lab.perception.representation_study \
  --manifest freeze.json --trials trial.jsonl --labels labels.jsonl \
  --outputs predictions.jsonl --output paired.json
```

1. Pre-register independent DEV query and gallery sessions. Reserve holdout
   sessions by ID only. Use I06 export trials with one annotated target frame
   per episode. Select frames before examining outputs. Use the same candidate
   catalog, hardware, timing boundaries and memory accounting for all runs.
2. Keep truth separate. Each Label v1 contains episode_id, origin_id,
   instance_id, conditions (any of similar, occlusion, dusk) and verified_mask.
   A mask contains width, height and sorted unique row-major foreground pixels
   indexed from zero. Have a second annotator check the target and mask.
3. For each episode produce one Output v1 for each of segformer_v21, instance
   and multiview. Supply episode_id, origin_id, variant, profile_sha256,
   gallery_origins (at least one view for any claimed identity and at least
   two distinct views for multiview), detected_mask
   or null, automatic, verified and verified_mask_sha256. Hash the compact
   Mask.model_dump_json() UTF-8 bytes. The automatic run uses no annotations.
   Run verified separately with just the reference mask, withholding identity.
   Each decision records tracked, nullable instance_id, latency_ms and
   peak_bytes. Keep misses as explicit rows with no track or identity.
4. Seal a Manifest v1 with partition dev, trials_sha256, labels_sha256,
   outputs_sha256 over exact files, profiles mapping variants to frozen
   profile digests, dev_sessions, reserved_sessions and gallery mapping view
   origin digests to session IDs. Use lowercase SHA-256 and version 1 for
   each v1 record. The schemas in representation_study.py define all types.

Detection rate measures returned target masks per labeled query. Mean IoU
uses returned masks only. Identity coverage counts correct and wrong answers
over all queries. Miss, lost track, refusal, wrong and correct are exclusive.
The verified pass isolates downstream errors. Empty strata have null rates,
while strata with no decisions and positive support have zero coverage.
Latency uses nearest-rank p95. The report retains the baseline for independent
qualification. A digest pins declared evidence but cannot prove that gallery
views are distinct perspectives or that predictions were blinded. Audit both
during collection before interpreting results.
