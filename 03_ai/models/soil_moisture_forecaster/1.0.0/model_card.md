# Model card: soil_moisture_forecaster-1.0.0

## What it does
Forecasts soil moisture 15, 30 or 60 minutes ahead (the `ai_forecast_horizon_minutes` setting) from the latest readings, the recent trend, the pump state and the active plant profile's start and stop thresholds. It only forecasts. Recommendations are made by a separate layer and only the rule-based controller can act (plan rule 10).

## Model
- Algorithm: random forest (one model per horizon, predicting the change in moisture), feature set `B_threshold_margins` (13 inputs).
- Chosen on validation data by a rule fixed beforehand (best mean validation MAE; within 1 % the simplest wins). Runner-up: gradient boosting.
- Trained on the train split only, 52,789 of 526,729 rows (every 10th minute of each experiment).
- Library versions: scikit-learn 1.9.1, numpy 2.5.4, pandas 3.0.6, joblib 1.6.0 (see `requirements.lock.txt`). The artifact is refused under a different scikit-learn major.minor version.
- File: `forecaster.joblib`, SHA-256 `b3f77874848de3192d1f6bb9c60e303d7f0b9a6d70a92ab10bf36d66cf251a90`.

## Data
Dataset `dataset-1.0.0`: 2000 simulated experiments; train / validation / test samples 526,729 / 121,553 / 162,093. Whole experiments never cross splits. Simulator data only.

## Performance (test split)
- 15 min: MAE 2.0622 vs 5.5682 for persistence (63.0% better).
- 30 min: MAE 3.1026 vs 7.4514 for persistence (58.4% better).
- 60 min: MAE 4.4564 vs 8.4048 for persistence (47.0% better).

## Known weaknesses
- **While the pump is on** the forecast is much less accurate: at 30 min MAE 6.4356 vs 2.4194 while off, and only 14.3% better than persistence. How fast soil wets depends on the emitter and soil, which the model cannot see until watering has run for a while.
- Very wet soil (85 % and above) is rare in the data; the test sample there is small, so its error figures are uncertain.
- It relies on the profile thresholds because the pump is switched around them; it will mis-forecast if the real controller follows a different rule.
- Trained on simulator data with simulated sensor noise. Real sensor noise, soil physics and emitters are unvalidated.

## Intended use and limits
Use the forecast as an input to threshold-timing and recommendations, with the rule-based controller keeping all protections. Do not treat simulator success as evidence of agronomic benefit; validate on documented real sensor data before relying on it. Inputs must be complete: with a missing or invalid input the system must show no forecast, not a guess.
