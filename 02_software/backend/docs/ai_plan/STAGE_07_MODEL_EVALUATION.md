# Stage 07: Model evaluation

**Status:** evaluation done. **Verdict: the forecaster is accepted for moisture forecasting; the threshold-timing criterion failed, so a decision is required before stage 08 (plan rules 1 and 11).**
**Model:** `soil_moisture_forecaster-1.0.0` (frozen, file unchanged, SHA-256 verified).
**Evidence:** `03_ai/reports/stage07/EVALUATION_STAGE07.md` (full tables) and `evaluation_stage07.json`, `03_ai/tests/test_stage07.py` (13 tests).

## What was done
1. **Independent holdout.** The stage 05 test split was used once in stage 06 (plan rule 8), so it was not reused. A new raw run was generated with a different master seed (77070; 500 experiments, 100 per scenario, measurement noise, 60 s interval) and prepared with the same pipeline (`dataset-stage07-holdout`, 202,622 samples). A check proves that no experiment seed overlaps the training data. Nothing was tuned or retrained.
2. **Dataset rebuild check.** The stage 06 dataset is not committed, so it was rebuilt from the documented commands. Every file matched the recorded SHA-256 except `DATASET_CARD.md` (it contains generation metadata); the numeric data is bit-identical.
3. **Acceptance criteria fixed in code before the holdout numbers were seen** (`stage07.py`, `CRITERIA`).
4. **Cases of plan section 9.1:** drying and watering scenarios, steady conditions (slow evaporation), soil temperature bands, profile thresholds and hysteresis gap, evaporation and watering-rate classes, sensor noise levels, pump on/off and pump just switched, moisture bands, unseen experiments, and 102 input-robustness cases.

## Results
| Horizon | Holdout MAE | Persistence MAE | Improvement (95 % interval) | Bias | Stage 06 test MAE |
|---:|---:|---:|---|---:|---:|
| 15 min | 2.01 | 5.45 | 63.1 % (61.5 to 64.6) | +0.07 | 2.06 |
| 30 min | 2.96 | 7.16 | 58.6 % (56.8 to 60.4) | +0.07 | 3.10 |
| 60 min | 4.34 | 8.13 | 46.6 % (44.1 to 49.1) | +0.05 | 4.46 |

The model generalises to unseen experiments at the same level as the stage 06 test. It beats persistence in every stratum with at least 200 samples; no stratum has a bias of 2 points or more.
Weakest areas (30 min): pump ON (MAE 5.75 against 2.41 when OFF, only 15 % better than persistence), pump just switched (4.43), fast evaporation (4.10) and the low watering-rate class (44 % better, bias +0.84).

| Criterion | Result |
|---|---|
| meaningful_improvement, matches_stage06_test, no_weak_stratum, no_large_stratum_bias | pass |
| input_robustness | pass **after hardening** (see below) |
| batch_matches_loader | pass |
| **timing_beats_trend** | **FAIL** |

## Finding 1: the loader accepted impossible inputs (fixed)
Before stage 07, 74 of 88 invalid inputs were refused. Forecasts were wrongly produced for a soil temperature of 500 or -90 C, `pump_state` 2 or 0.5, other flags outside 0/1, negative durations, moisture changes of 1e6, thresholds outside 0-100 and a boolean moisture. `artifact.py` now refuses everything outside physical bounds (the telemetry schema ranges, 0/1 flags, non-negative durations, changes within +/-100 points) and rejects booleans for non-flag fields; values that are only outside the *training* range still produce a forecast with a warning. After the change 88 of 88 invalid inputs are refused and 14 of 14 valid boundary inputs work. The model file and its contract are unchanged; only the loader's input checks changed.

## Finding 2: threshold timing cannot be derived from the three forecast points (decision needed)
Plan 2.1 proposes to derive Time-to-Threshold and Watering Need from the moisture forecast. Tested exactly that: the path (now, +15, +30, +60 min) is interpolated and its first crossing of the profile threshold is the predicted crossing; the actual crossing is the first observed reading at or beyond the threshold within 60 minutes.

| | Crossing detection (F1) | Median absolute timing error |
|---|---:|---:|
| Start threshold, forecast path | 0.05 (recall 2.6 %) | 41 min (on the 2.7 k detected cases) |
| Start threshold, linear-trend baseline | 0.92 (recall 87 %) | 1.0 min |
| Stop threshold, forecast path | 0.003 (recall 0.2 %) | 7.5 min (17 cases) |
| Stop threshold, linear-trend baseline | 0.52 (precision 36 %, recall 91 %) | 1.5 min |

**Why:** in the data the controller starts the pump as soon as the soil reaches the start threshold, so by the +15/+30/+60 minute points the moisture is already rising again. The forecast at those points is accurate (that is what stage 06 measured) but it never shows the dip below the threshold, so a crossing between the points is invisible. The same holds for the stop threshold. This is a property of the plan's derivation under closed-loop control, not a defect of the forecaster, and it is partly a simulator property (the simulated pump follows the hysteresis rule exactly). In MANUAL mode with a slow user the real dip would be deeper; that is untested.

Consequence: Watering Need Probability and the "soon" alerts of plan 10.1 / 2.4 cannot be built from this forecast path alone.

## Options (the decision is yours; plan rule 11)
1. **Trend-based timing.** Keep the forecaster for Moisture Forecast; estimate time-to-threshold from the current rate of change (the baseline above) with pump-state conditions. No training; strong on the start threshold, noisy on the stop threshold.
2. **Dedicated timing/need model (recommended).** Train a second small model version on the targets the dataset already contains (`minutes_to_*_threshold`, `label_watering_need_*`, `*_crossed`), using the stage 06 procedure (validation only, rule fixed in advance, the trend baseline as the bar to beat), then evaluate once on a fresh holdout. Plan 2.1 left room for this ("we do not assume three separate models"); the evidence now justifies it.
3. **Hybrid.** Start with option 1 in stage 08 and add option 2 only if it beats the trend baseline by a margin fixed in advance.

## Limits
Everything is simulator data (rule 9). Temperature changes only as the simulator's slow drift (about 6 C range per run). Profile changes are covered across experiments (different thresholds), not as a threshold changing during a run. The pump-ON weakness from stage 06 remains.

## Reproduce
```bash
# from 02_software/backend
python -m ai_dataset_simulator --out ../../03_ai/data/datasets --run-name raw-stage07-holdout-500exp-seed77070 --raw-only --noise-model measurement --seed 77070 --experiments-per-scenario 100
python -m ai_dataset_simulator.prepare --raw-run ../../03_ai/data/datasets/raw-stage07-holdout-500exp-seed77070 --name dataset-stage07-holdout
# from 03_ai (PYTHONPATH=src)
python -m soil_moisture_forecaster.stage07 --holdout data/datasets/dataset-stage07-holdout --raw-holdout data/datasets/raw-stage07-holdout-500exp-seed77070 --model-dir models/soil_moisture_forecaster/1.0.0 --train-dataset data/datasets/dataset-1.0.0
python -m soil_moisture_forecaster.render_stage07 --robustness-before reports/stage07/robustness_before_hardening.json
```
