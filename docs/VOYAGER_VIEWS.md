# Voyager view budgets on DEV

Run from the module with the module on the Python path. Use a private directory
for the input and a new report. The CLI reads local metadata only.

```sh
python -m venom_module_cooperation_lab.perception.voyager_views \
  --root /private/lab --input /private/lab/dev.jsonl \
  --output /private/lab/budget.json --slots 30 --cycle 6
```

Each JSONL line contains both views for a logical slot. Example row

```json
{"partition":"diagnostic_dev_only","condition":"daylight_offline","window":"window_01","slot":0,"rider":{"contains_person":true,"elapsed_ms":18.4},"xiaomi":{"contains_person":false,"elapsed_ms":27.0}}
```

Supply contiguous zero-based slots within each condition and window. Conditions
are `daylight_offline` and `dusk_offline`. Use two digits after `window_`.
An optional independent boolean `human_label` for person presence must cover
every pair when used. Verify annotation provenance and the DEV split upstream.
The CLI checks row declarations and cannot authenticate the labels.

Choose the horizon and even cycle before the session. Every window must span
the horizon, which must contain complete cycles. The report counts discarded
tails. Each single camera runs twice per cycle, at the beginning and midpoint.
The pair runs both cameras at the beginning and combines signals with OR.
All policies carry the last decision forward and reset at each window.
Two frame analyses per cycle provide equal call budgets. Their historical
elapsed sums can differ. These sums do not predict live latency.

Every policy is scored on the same slots against OR and AND of both archived
signals and against human labels when supplied. OR inherently favors the
pair on sampled slots. AND requires both detectors to agree on presence.
Neither proxy establishes actual presence. TP, TN, FP and FN count slots.
Results cover this fixed sampling phase. They do not authorize deployment.

## Distributed evidence replay

The offline `perception.voyager_distributed` CLI combines the paired-view
archive, a validated natural-calibration profile, historical K0 landmark
proposals, and the I10 temporal and synthetic motion reports. Run
`python -m venom_module_cooperation_lab.perception.voyager_distributed --help`
for the required paths. It verifies the archive image hashes, local support
corners, frame binding and replay lineage. The report includes encoded JPEG
bytes at equal call budgets and landmark coverage by source combination.
Qualification remains blocked without matched spacetime observations and
independently verified camera registration. Local planar calibration applies
only to its bound image and marked region.

## M15 trajectory evaluation

The [mobile trajectory protocol](MOBILE_TRAJECTORY.md) evaluates ATE, RPE and completeness against a declared external metric reference. Its synthetic matrix and reports remain diagnostic.
