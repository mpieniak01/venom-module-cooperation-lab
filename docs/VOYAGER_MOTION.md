# Voyager motion · synthetic DEV only

Run from the module root with a Python environment containing the module dependencies.
Use a fresh filename in an existing private directory below the working directory.
The CLI refuses to overwrite an existing report.

```sh
python -m venom_module_cooperation_lab.perception.voyager_motion --scenes 96 --output motion.json
```

The benchmark takes no sensor input. It creates 1–512 paired scenes with four
disjoint views of four tracks each. Every scene shuffles two instances each of
still, straight, stop, reverse, turn, braking, acceleration and circular motion.
Positions are local displacements in arbitrary units. Past measurements are
0.5 s apart with lag 0/0.5/1 s and Gaussian noise σ 0/0.15. View membership
is fixed and known. The two forecasts hold the last sample or extrapolate
constant velocity. Their absolute difference is available before the decision.
The selector receives only those differences and a seed.

- Compare no request, four random tracks, four largest differences, a random
  frame and the frame with largest summed difference. Ties favor earlier indices.
  All requests reserve four track slots. A view is charged once even if hidden.
  A track plan may need multiple views. Compare the two frame variants for a
  strict one-view budget.
- At each horizon (0.5, 1, 2 s), a successful request returns an exact
  position aged 0 or 0.5 s without extrapolation. Visibility is perfect,
  independently sampled per track or shared within each view (both sampled
  conditions have 50% visibility). Identical masks apply to all strategies
  in each scene and condition. Missing reads leave the forecast in place.
  No forecast updates the immutable history or counts as a confirmation.
- JSON rows report Euclidean errors across **all** tracks, the p95 of scene
  means, requested view counts, total successful track reads and scenes with
  zero reads. Every p95 uses nearest rank. Replicated rows reuse scenes.

These are simulated acquisition costs. Camera latency, detector errors,
overlapping fields of view and ID switches require separate measurements.
No model is trained and no device, held-out dataset or persistent world state
is accessed.
