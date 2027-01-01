# Mobile trajectory evaluation in Cooperation Lab

This protocol measures pose and relative motion error in a declared common world
frame. Its output is a diagnostic DEV report. Physical qualification requires
separate metrological evidence and held-out trajectories.

## Evidence contract

Each trajectory declares `session_id`, `frame_id`, `clock_id`, `source_id` and
`evidence_sha256`. Both trajectories must use the same session, metric frame and
clock. Distinct source identifiers and digests are required. The association
protocol does not establish that the reference and the estimate are physically
independent. The producer must supply that evidence before qualification.

Every pose has a unique `sample_id`, a strictly increasing integer
`timestamp_ms`, the translation `position_m` and a unit quaternion
`rotation_xyzw`. The explicitly declared convention is metres, right-handed,
and `body_to_frame` (quaternion rotates body vectors into the world frame).
The reference must contain at least two poses. Any frame transform or clock
conversion must be established upstream and retained with the source evidence.
Matching requires both sample ID and timestamp equality. No fitted alignment,
scale correction, time shifting or interpolation is performed by the protocol.

## Measurements and completeness

- Absolute translation error (ATE) is the Euclidean distance of the matched
  world-frame positions. Absolute orientation error is the shortest geodesic
  angular distance of the rotations, in degrees.
- Relative pose error (RPE) compares adjacent reference pairs. For pose transforms
  `T_i` and `T_j`, each trajectory supplies `T_i^-1 T_j`. Translation is
  compared in the starting body frame, and relative orientation is compared
  by geodesic angular distance. Both errors report the count, root mean square
  (square root of the mean of squared errors), and maximum. Missing support is
  represented by `null` metrics.
- Pose coverage is the count of exact associations divided by the complete
  reference pose count. Pair coverage uses the complete reference adjacency
  count (`reference_count - 1`). A missing pose invalidates every incident pair;
  a gap exceeding `max_pair_gap_ms` invalidates that pair. The denominator
  includes such pairs. Extra samples and timestamp mismatches are reported.
- The explicit `limits` object contains ATE translation RMSE/maximum (m), ATE
  rotation RMSE (degrees), RPE translation RMSE (m), RPE rotation RMSE (degrees),
  minimum pose/pair coverage and maximum adjacency gap (ms). Reports record the
  limits and evidence scope. Incomplete support, incompatible scopes, extra
  samples, timing mismatches or any failed limit reject the evaluation. A score
  derived from partial support remains available for diagnosis.

## Replay

Run the published synthetic DEV matrix from the Lab checkout using the active
project Python interpreter. Create an output directory first and use a new
filename on every run.

```bash
python -m venom_module_cooperation_lab.perception.mobile_trajectory \
  --root /tmp/lab-trajectory --output /tmp/lab-trajectory/matrix.json
```

The matrix is deterministic and covers straight motion, rotation in place, and
a square loop. Each path is evaluated under exact measurements, bounded and
large drift, rigid position and orientation offsets, scale error, quaternion
sign reversal, loss and recovery, wrong relocalization, reference time gaps,
timestamp offset, clock/frame mismatch, and missing estimate. Scale error is
unobservable on rotation in place. A low RPE alone cannot rule out a global
position offset. A low ATE on matched samples alone cannot prove coverage.

To evaluate an explicit input object matching `EvaluationInput` (reference,
estimate and limits), place its JSON in the local trusted root and pass it to
`--input`. The CLI bounds input size and writes a new private report using
exclusive creation.

```bash
python -m venom_module_cooperation_lab.perception.mobile_trajectory \
  --root /tmp/lab-trajectory --input /tmp/lab-trajectory/input.json \
  --output /tmp/lab-trajectory/evaluation.json
```

`thresholds_met` describes the configured diagnostic profile on this input.
`qualification_available` is always false, including for the exact synthetic
cases. The CLI has no device, calibration, localization, or actuation side
effects.
