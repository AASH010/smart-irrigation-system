# ai_dataset_simulator (AeroSoil AI Hybrid Rebuild, stages 01 and 05)

A standalone generator and preparation pipeline for the AI training dataset. It **never modifies the main
simulator** (`simulators/`): it only imports `SimulatedStation` (soil physics and the Telemetry v2 payload) and the base
scenarios, and works on a copy of their settings. It never reads or writes the backend database or the real plant profile.

## Two commands

```bash
cd 02_software/backend

# 1. Generate the RAW layer (simulated telemetry, experiment log, internal profiles, manifest)
python -m ai_dataset_simulator --out ./ai_dataset_output --run-name raw-v2 --raw-only --seed 20260 --experiments-per-scenario 200

# 2. Prepare the FINAL dataset (quality policy, features, targets, train/validation/test, documents)
python -m ai_dataset_simulator.prepare --raw-run ./ai_dataset_output/raw-v2 --name final-v2
```

Useful extras: `--noise-model measurement` puts the noise on the sensor reading (0.1 % resolution) instead of the soil state, which keeps the noise independent of the publishing interval (default `state` = main-simulator behaviour); `--plan-only` prints the experiment-matrix fingerprint without simulating; `--config file.json` sets any
`DatasetConfig` field; `AI_DATASET_OUTPUT_DIR` sets the default output folder.
Without `--raw-only` the generator also writes the older preliminary `train.csv` / `test.csv` (stage 01 layout).

**Policy:** existing runs are never overwritten (exit code 2). Everything is written to a temporary folder and renamed, so a
failure never leaves a half-written dataset.

## Output

| Layer | File | Content |
|---|---|---|
| raw | `raw_telemetry.csv` | every telemetry message (7 metrics, `timestamp`, `pump_state`, `device_id`, `schema_version`) + `experiment_id`, profile id/version, `valid`, `reject_reason`. A null is an empty cell, never 0 |
| raw | `experiments.csv` | per experiment: scenario, seed, simulator settings, profile id/version and thresholds, start/end time, duration, valid/rejected counts and reasons, pump summary |
| raw | `profiles.json` | the internal experiment profiles and their versions |
| raw | `dataset_manifest.json` | config, seeds, matrix version and fingerprint, counts, integrity checks, SHA-256 of every file |
| prepared | `train.csv`, `validation.csv`, `test.csv` | model samples (metadata + features + targets) |
| prepared | `feature_contract.json` | features, targets, definitions, time rules, what is excluded and why |
| prepared | `splits.json`, `preparation_report.json`, `prepared_manifest.json`, `DATASET_CARD.md` | split method and members, quality counts, per-split distributions, warnings, checksums |

## Design notes

1. **Internal plant profile** (`profile.py`): same fields and validation rules as the backend profile (a test compares them), but a separate object. Changing it between experiments produces a new version.
2. **Experiment matrix** (`matrix.py`, version 2.0): seeded and reproducible; categorical dimensions (evaporation, watering gain, noise, pump start state) are cycled so coverage holds even for small runs. All values are simulator experiment values, **not agronomic recommendations**. Fault scenarios are rejected here (plan 3.3).
3. **Pump driver** (`engine.py`): a simple stand-in that honours the profile thresholds, `max_runtime_s`, `min_off_s` and `daily_cap_s`, so the data contains drying, watering and transitions. It is not the backend Pump Controller and not a model target.
4. **Simulated clock**: no wall clock; every experiment has its own non-overlapping time span.
5. **Quality policy** (`samples.py`): raw readings are used only if valid, complete, in range, not duplicated and newer than the previous accepted reading. Gaps are never filled; a sample needs every lookback and every future path point within 1.5 x the telemetry interval.
6. **Time rules**: features use readings with `timestamp <= t` only; targets use later readings only.
7. **Targets**: moisture at path points (5, 10, 15, 20, 30, 45, 60 min), time to the start/stop threshold with censoring (empty value + flag), and a purely temporal watering-need label per selectable horizon (15/30/60 min).
8. **Thresholds** are metadata and target definitions, **not model features**. pH, EC and NPK stay in the raw layer only.
9. **Split**: whole experiments, stratified by scenario in blocks, best of 200 seeded candidates by experiment-covariate balance (labels and scores are never used). Validation is for model selection; test is for the final evaluation only.
10. The default telemetry interval is 60 s (firmware sends every 5 s); features are defined in minutes from real timestamps, so they do not depend on the interval.
11. Simulator data does not prove real agronomic efficiency.

## Tests

`tests/test_ai_dataset_simulator.py` (generator), `tests/test_plan_stage02_profile_contract.py`,
`tests/test_plan_stage03_telemetry_audit.py`, `tests/test_plan_stage05_dataset_preparation.py`.
