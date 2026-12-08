# Stages 05b-07b: data, training and evaluation for the plan-change-001 tasks

**Status:** done. **Verdict: accepted as a simulator-validated prototype** (all 12 acceptance criteria passed). Nothing here is field-validated.
**Models:** `03_ai/models/time_to_start/1.0.0` and `03_ai/models/moisture_forecast_no_irrigation/1.0.0` (verified loading: SHA-256 and scikit-learn version, as in stage 06).
**Evidence:** `03_ai/reports/stage07b/EVALUATION_V2.md` and `evaluation_v2.json` (all tables), `03_ai/tests/` (unit tests), plan change `PLAN_CHANGE_001_AI_TASKS.md`.
The v1 moisture forecaster (`soil_moisture_forecaster-1.0.0`) is kept untouched as history; it forecast the closed-loop future (pump decisions included) and is **superseded** by the no-irrigation model.

## The three tasks
| Task | Input | Output | Applies when |
|---|---|---|---|
| 1. Time-to-Start-Threshold | latest reading, recent changes/rates, pump history, `moisture_start_pct` | minutes to the start threshold: P10, P50 (expected), P90 (uncertainty range); P90 may be capped ("240 min or more") | pump OFF and moisture above the start threshold; refreshed with every reading; not applicable once watering starts |
| 2. Moisture Forecasting (optional) | latest reading, recent changes/rates, pump history (no thresholds) | moisture at +15, +30, +60 min **assuming the pump stays OFF** | pump OFF; independent of task 1 |
| 3. Watering Need Prediction | the time distribution of task 1 | P(start threshold reached within 15 / 30 / 60 min), isotonic-calibrated | same as task 1 |

## What was changed in the data (stage 05b)
- **No-irrigation targets are real, not relabelled.** A new opt-in scenario `no_irrigation` was added to the separate dataset simulator (`ai_dataset_simulator`; the main simulator is untouched, rule 2): the pump driver never starts the pump, start moisture ranges over the whole scale above the start threshold, every matrix variation is kept. The experiment-matrix fingerprint of the existing datasets is unchanged (checked), so dataset 1.0.0 stays reproducible.
- **Task 2 targets:** moisture at +h minutes, valid only if the pump is OFF at every reading from now to that reading. Training data = the no-irrigation runs + pump-OFF windows of the closed-loop runs in which no pump start occurs inside the horizon.
- **Task 1 target:** minutes until the first later reading at or below the start threshold, capped at 240. In the raw data the pump never starts before the threshold is reached (0 of 701,828 eligible readings), so the observed time is exactly the "pump stays OFF" time. Readings whose experiment ends before the cap without reaching the threshold are dropped (censored, unknown); 11 % of eligible readings in the training runs.
- **One feature implementation** (`irrigation_ai/features.py`) is used by training and by the Backend (no train/serve skew); a test proves identical values with a 20-minute reading window plus the live pump history.
- Roles: training = 1700 closed-loop experiments (the stage 05 train and test split experiments; the v1 test result is not reused for these new tasks) + 500 no-irrigation experiments; calibration and early checks = 300 + 100 validation experiments; **holdout** = 500 closed-loop experiments (seed 77070) + 150 no-irrigation experiments (seed 77071), never used for fitting or calibration. Every third reading is used for training (neighbouring readings are almost identical).

## Models
Gradient boosting (scikit-learn `HistGradientBoosting`, 250 iterations). Task 1: quantile regression of log(1 + minutes) at 11 levels (5 %...95 %); P(within h) is read from the interpolated cumulative distribution and calibrated per horizon by isotonic regression on validation experiments. Task 2: one regressor per horizon for the moisture change. The independent direct classifiers (plan change section 4.3) were trained for comparison only and are not shipped.

## Results on the independent holdout (details in the report)
- **Task 1:** median absolute error of P50 = 1.3 min; mean absolute error 5.7 min over all eligible readings (1.6 min when the true time is under 30 min, 2.5 min under 60 min). The best simple trend baseline (current 5-minute rate) has 24.1 min, so the percentage gain (76 %) mostly shows that this naive baseline is poor right after watering. The P10-P90 range contains the true time 77.4 % of the time (nominal 80 %), mean width 17.8 min.
- **Task 3:** calibrated; expected calibration error and Brier scores are in the report; the derived probabilities are within 10 % of an independent classifier's Brier score (rule fixed in advance), so the derived method from the plan change is kept.
- **Task 2:** on no-irrigation runs MAE is 0.21 / 0.30 / 0.47 moisture points at 15 / 30 / 60 min against 1.8 / 3.5 / 6.6 for persistence. A plain linear trend is already strong there (0.24 / 0.34 / 0.53), so the model gains only about 11-13 % over it; on closed-loop windows without a pump start the model is far better than the trend (0.54 / 0.76 / 1.06 against 3.4 / 5.4 / 6.2).
- **Input robustness:** 122 invalid inputs on both models, none accepted; inapplicable states return `NOT_APPLICABLE` instead of a number.

## Known weaknesses and limits (read before trusting the numbers)
1. **Simulator physics is regular.** Evaporation is nearly deterministic in the simulator, which is why errors are small. Real soils (cracks, layers, rain, irrigation unevenness, sensor drift) will be noisier. These results do not predict field accuracy.
2. **The uncertainty range is too narrow when the threshold is far away.** When the true time is 120 minutes or more the P50 error is 15.6 min and the P10-P90 range covers the true time only 64 % of the time (68 % in the no-irrigation runs and 69 % when moisture is 60 % or higher); slow-evaporation soils show the same pattern (P50 error 10.8 min, coverage 72 %). Near the threshold (true time under 30 min) coverage is 79 % and the error 1.6 min. The alert policy only acts on near-term predictions, but the Dashboard must not present far-ahead ranges as precise.
3. **Right after watering** (pump stopped less than 15 minutes ago) the P50 error is 8.3 min against 4.9 min otherwise; simple rate baselines are far worse there (56.8 min), but the model is also less accurate than usual.
4. **No stop-side prediction.** There is no model for the time to the stop threshold; the stop event is only detected when it actually happens.
5. **The test split of dataset 1.0.0 was used to train v2** (it was only ever used to evaluate the v1 model); the v2 evaluation uses fresh runs only.
6. **Improving accuracy** (richer simulator physics, a wider unpredictable matrix with realistic soil, drying/watering-rate and environment variation, and finally training and testing on real data) may help, but any improvement must be demonstrated by the same evaluation.

## Reproduce (from `03_ai`, after generating the raw runs listed in `DATASETS.md`)
```bash
python tools/v2/build_frames.py main && python tools/v2/build_frames.py noirr
python tools/v2/build_frames.py holdout_closed && python tools/v2/build_frames.py holdout_noirr
python tools/v2/train_time_to_start.py && python tools/v2/calibrate_time_to_start.py
python tools/v2/train_moisture.py && python tools/v2/package_models.py
PYTHONPATH=src python -m irrigation_ai.evaluate_v2 && PYTHONPATH=src python -m irrigation_ai.evaluate_stage08
PYTHONPATH=src python -m irrigation_ai.render_v2
```
