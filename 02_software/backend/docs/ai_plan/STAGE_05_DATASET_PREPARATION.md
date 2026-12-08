# Stage 05: Dataset Preparation

**Status:** pipeline implemented and tested. The dataset **size is waiting for your decision** (stage 04 document).
**Evidence:** `tests/test_plan_stage05_dataset_preparation.py` (20 tests); full backend suite: 514 passed.

## Pipeline

`raw run` (verified by SHA-256 against its manifest) -> reading quality policy -> samples (features + targets) ->
whole-experiment split -> documents. The raw layer is never changed and never deleted (plan rule 7).

```bash
python -m ai_dataset_simulator --out ./ai_dataset_output --run-name raw-v2-1000 --raw-only --seed 20260 --experiments-per-scenario 200
python -m ai_dataset_simulator.prepare --raw-run ./ai_dataset_output/raw-v2-1000 --name final-v2-1000
```

## Quality policy (plan 7.5)
A raw reading is used only if: valid in the raw file, required fields present (EC and NPK may be null), inside the schema ranges,
not a duplicate `(device_id, timestamp)`, and newer than the last accepted reading. Dropped readings are counted per reason in the
report. Gaps are never filled: a sample exists only when every lookback and every future path point has a real reading within
1.5 x the telemetry interval. (The tests inject invalid, duplicate, stale and out-of-range rows and show each is excluded.)

## Features (model inputs, 11)
`soil_moisture_pct`, `soil_temperature_c`, `pump_state`, `moisture_change_5m`, `moisture_change_15m`,
`moisture_rate_5m_pct_per_min`, `moisture_rate_15m_pct_per_min`, `minutes_since_last_watering`, `no_watering_in_history`,
`pump_state_duration_min`, `pump_state_duration_censored`. All use readings at or before `t`, with real timestamps; a test changes every
later reading and shows the features do not move. The two flags mark censored values (never watered / state unchanged since the first reading).

## Targets (14)
* `target_moisture_{5,10,15,20,30,45,60}m`: moisture of the first reading at or after `t + p` (a path to build the forecast from).
* `minutes_to_start_threshold`, `minutes_to_stop_threshold`: first observed crossing within the 60-minute window (0 if already there); **empty plus `*_crossed = 0` when not reached (censored)**.
* `label_watering_need_{15,30,60}m`: 1 if any observed reading in the next H minutes is at or below the start threshold. A purely temporal definition of the observed path; it does not imitate pump decisions.

## Not model inputs
Thresholds and profile ids are metadata (and define the threshold targets) but are not features (plan 7.3). pH, EC and NPK stay in the raw layer only. Descriptive profile fields are not in the samples.

## Split
Whole experiments never cross train, validation and test (tests check ids, scenarios present in each, and no sample whose experiment belongs to another split).
Stratified by scenario in blocks; the best of 200 seeded candidates by balance of experiment covariates (thresholds, temperature, evaporation, gain, noise, initial moisture) is kept; labels and scores are never used. **Validation is for model selection; test is for the final evaluation in stage 07 only (plan rule 8).**

## Traceability and reproducibility (plan rules 5 and 12)
Every sample carries `experiment_id`, `raw_seq` (its raw row), profile id and version, seed, thresholds and data source; tests follow samples back to the raw rows and profiles and check the future targets against the raw future readings.
The same raw run and settings reproduce identical sample files; `prepared_manifest.json` stores the raw checksums, matrix fingerprint, settings, quality counts and the checksum of every output; `feature_contract.json` is versioned (1.0).
Existing datasets are never overwritten; a tampered raw file or a folder that is not a raw run is refused.

## Pilot B result (200 experiments)
Quality: 96,200 raw readings, none dropped; samples skipped by design: 3,083 without enough history, 12,081 without a full future path.
Splits: 52,678 / 12,156 / 16,202 samples. One coverage warning (moisture 90-100 %, 0.15 % of samples). Details: `preparation_report.json` and `DATASET_CARD.md` of each prepared dataset.

## Limits
* Simulator data does not prove real agronomic efficiency (rule 9); real documented sensor data is needed before any real-world claim.
* Soil above about 85 % moisture is rare (see stage 04).
* The pump driver is a simulation stand-in, so pump-related features reflect its hysteresis behaviour, not real farmers or the real controller.
