# Offline spatial geometry evaluation

Run the independent evaluator on a frozen study bundle using the Lab Python environment.

```bash
python -m venom_module_cooperation_lab.perception.geometry_study \
  --root /path/to/study --manifest /path/to/study/manifest.json \
  --map /path/to/study/map.json \
  --calibration camera-a /path/to/study/calibration.json \
  --truth /path/to/study/truth.jsonl \
  --predictions /path/to/study/predictions.jsonl --partition test
```

The manifest is a versioned GeometryManifest. Use GeometryCase and GeometryPrediction for each line of the truth and prediction streams. The map file is the canonical map document, excluding its catalog envelope. Hash its exact bytes (the Vision MapDocument digest). The evaluator verifies the canonical JSON representation, schema version, reference-frame identity and presence of validated reference layers; Vision remains the owner of the full map geometry schema. Also freeze the truth stream and each calibration artifact by SHA-256. Supply one calibration argument per manifest entry.

The reference uses right-handed metric XYZ with Z up, or explicit right, forward, up axes. Select the same fixture or measured origin in the study manifest and predictions. Sessions declare a disjoint dev or test partition. Fit and check cases are distinct. Qualified predictions must use the declared map revision, calibration and reference frame, and the same clock for measured capture and pose within the manifest tolerance. The evaluator reports the check partition, qualified coverage, position residuals, coverage of the predicted position error bounds, unknown outputs, relation and zone performance, and timing for each source and session. A prediction record is required for every case. Record an unavailable result explicitly with status unavailable, which the evaluator counts as unknown.

The evaluator checks evidence bindings and reports metrics. Physical collection, source calibration, independent ground truth and study decisions are the responsibility of the study workflow.
