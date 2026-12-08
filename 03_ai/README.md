# AeroSoil AI: soil-moisture forecaster

The new AI model of the AeroSoil rebuild (master plan stages 06 and later). It forecasts **soil moisture 15, 30 or 60 minutes ahead**
(the `ai_forecast_horizon_minutes` setting, since removed by plan change 001). The previous pump ON/OFF classifier lives untouched in `../03_ai_legacy/` and is still the model the
backend loads until stage 09 integrates this one.

| Path | Content |
|---|---|
| `src/soil_moisture_forecaster/` | `features`, `data` (checksum-verified dataset loading), `models` (the four candidates), `metrics`, `compare` (stage 06 comparison and selection), `train`, `evaluate_final`, `artifact` (verified loader and safe inference; physical-bound input checks since stage 07), `robustness`, `timing` (Threshold Timing Error), `stage07`, `render_stage07`, `render_docs` |
| `models/soil_moisture_forecaster/1.0.0/` | the trained, documented model version (see below) |
| `reports/stage06/` | tuning and evaluation results of every candidate, `selection.json`, `COMPARISON.md` |
| `data/datasets/` | generated datasets (not committed: CSV files are git-ignored). `DATASETS.md` lists them and how to rebuild them |
| `reports/stage07/` | stage 07 evaluation on an independent holdout: `EVALUATION_STAGE07.md`, `evaluation_stage07.json`, robustness before hardening |
| `tests/` | 25 tests (stage 06, pytest) + 13 tests (stage 07, `python -m unittest tests.test_stage07`) |

## Current model: `soil_moisture_forecaster-1.0.0`

Random forest, feature set B (the 11 base features + distance of the moisture to the profile's start and stop thresholds), one model per horizon.
Trained on `dataset-1.0.0` (2000 simulated experiments). On 400 unseen test experiments the 30-minute mean absolute error is 3.10 moisture points
against 7.45 for "same as now" (58 % better, 95 % interval 56 % to 60 %); see `models/.../EVALUATION_REPORT.md`, `model_card.md` and its known weaknesses
(notably: much weaker while the pump is on).

Every model version folder contains: `forecaster.joblib`, `feature_contract.json` (feature order, units, sources, training ranges, null policy, SHA-256),
`training_config.json`, `dataset_reference.json` (dataset version and checksums), `selection.json`, `evaluation_report.json` and `.md`, `model_card.md`,
`environment.json` and `requirements.lock.txt`. Versions are never overwritten.

## Using it

```python
from soil_moisture_forecaster.artifact import Forecaster, InputError
fc = Forecaster.load("models/soil_moisture_forecaster/1.0.0")   # verifies SHA-256 and scikit-learn version first
forecast = fc.predict(inputs, horizon_min=30)                    # InputError on missing / null / NaN / out-of-range input: show "no forecast"
```

`inputs` = the 11 base features plus `moisture_start_pct` and `moisture_stop_pct` of the active plant profile.

## Rebuilding everything

```bash
# dataset (from 02_software/backend)
python -m ai_dataset_simulator --out ../../03_ai/data/datasets --run-name raw-matrix2.1-2000exp-seed20260 --raw-only --noise-model measurement --seed 20260 --experiments-per-scenario 400
python -m ai_dataset_simulator.prepare --raw-run ../../03_ai/data/datasets/raw-matrix2.1-2000exp-seed20260 --name dataset-1.0.0
# model (from 03_ai, PYTHONPATH=src)
python -m soil_moisture_forecaster.compare tune|evaluate --dataset data/datasets/dataset-1.0.0 --algo <algo> --fset <A_base|B_threshold_margins>
python -m soil_moisture_forecaster.compare select --dataset data/datasets/dataset-1.0.0
python -m soil_moisture_forecaster.train --dataset data/datasets/dataset-1.0.0 --version 1.0.0
python -m soil_moisture_forecaster.evaluate_final --dataset data/datasets/dataset-1.0.0 --model-dir models/soil_moisture_forecaster/1.0.0   # once per version
python -m soil_moisture_forecaster.render_docs --model-dir models/soil_moisture_forecaster/1.0.0
pip install -r requirements.txt && pytest
```

## Rules this folder follows
The test split is loaded only by `evaluate_final` (a test enforces it) and only once per model version. The model never commands the pump (plan rule 10).
Simulator success is not evidence of real agronomic efficiency; validate on documented real sensor data.

## Integration note for stage 09
The backend pins `scikit-learn==1.6.1` for the legacy model; this model was trained with 1.9.1 and its loader refuses another major.minor version.
The two cannot share one environment, so the switch has to retire the legacy model and move the backend's pin to the version in `requirements.lock.txt`.

## Version 2 (plan change 001, stages 05b-09)
| Path | Content |
|---|---|
| `src/irrigation_ai/` | `features` (shared with the Backend), `dataset_v2`, `modeling`, `runtime` (verified loaders), `recommendation` (stage 08), `evaluate_v2`, `evaluate_stage08`, render scripts |
| `models/time_to_start/1.0.0/` | time to the start threshold (P10/P50/P90) and calibrated 15/30/60-minute probabilities |
| `models/moisture_forecast_no_irrigation/1.0.0/` | moisture at +15/+30/+60 min assuming the pump stays OFF |
| `tools/v2/` | reproducible build, training, calibration and packaging scripts (intermediate files in `work/`, not committed) |
| `reports/stage07b/`, `reports/stage08/` | evaluation on independent holdout runs (`EVALUATION_V2.md`) and the alert-policy evaluation |
| `tests/` | `test_stage07.py` (13), `test_stage08_recommendation.py` (11), `test_runtime_features.py` (3); run with `PYTHONPATH=src python -m unittest discover -s tests -p "test_stage0*.py"` and `python -m unittest tests.test_runtime_features` |

`soil_moisture_forecaster-1.0.0` (v1) stays as history; it is superseded because it forecast the closed-loop future. All v2 results come from simulator data (prototype, not field-validated). The AI only predicts and recommends; the Backend rule-based layer owns threshold events and every pump command.
