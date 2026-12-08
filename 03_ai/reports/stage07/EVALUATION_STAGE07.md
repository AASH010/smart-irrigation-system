# Stage 07 evaluation: soil_moisture_forecaster-1.0.0

Independent holdout `dataset-stage07-holdout`: 202,622 samples from 500 experiments generated from a different master seed (no experiment seed overlaps the training data; the model was frozen, nothing was tuned). The stage 05 test split is not used here (plan rule 8).

**Verdict: NEEDS WORK: timing_beats_trend**

## Acceptance criteria (fixed in code before the holdout was evaluated)

| Criterion | Rule | Result |
|---|---|---|
| meaningful_improvement | 95 % interval of the relative MAE improvement over persistence is above 10 % at every horizon (holdout) | pass |
| matches_stage06_test | holdout MAE is within 15 % (relative) of the stage 06 test MAE at every horizon | pass |
| no_weak_stratum | in every stratum with at least 200 samples the model beats persistence at every horizon | pass |
| no_large_stratum_bias | absolute bias is below 2.0 moisture points in every stratum with at least 200 samples, at every horizon | pass |
| input_robustness | every invalid input is refused with InputError and every valid boundary input returns a forecast in 0-100 | pass |
| batch_matches_loader | the batch predictions used here equal Forecaster.predict on 300 random rows (same numbers as production inference) | pass |
| timing_beats_trend | for the start and the stop threshold: crossing-detection F1 is not below the linear-trend baseline and the median absolute timing error is at most 10 minutes | **FAIL** |

## Overall (holdout)

| Horizon | Model MAE | Persistence MAE | Improvement (95 % interval) | RMSE | Bias | Stage 06 test MAE |
|---:|---:|---:|---|---:|---:|---:|
| 15 min | 2.0089 | 5.446 | 63.1% (61.5% to 64.6%) | 3.7508 | 0.0673 | 2.0622 |
| 30 min | 2.9613 | 7.1587 | 58.6% (56.8% to 60.4%) | 5.1858 | 0.0741 | 3.1026 |
| 60 min | 4.3365 | 8.1264 | 46.6% (44.1% to 49.1%) | 7.286 | 0.0508 | 4.4564 |

## Strata at the 30-minute horizon (MAE; improvement over persistence; bias)

**scenario**

| Stratum | Samples | Model MAE | Persistence MAE | Improvement | Bias |
|---|---:|---:|---:|---:|---:|
| auto_recommend_off | 40532 | 2.6318 | 6.8359 | 61.5% | 0.122 |
| auto_recommend_on | 40514 | 2.7835 | 6.8964 | 59.6% | 0.0863 |
| drying | 40529 | 3.7682 | 8.7333 | 56.9% | 0.1067 |
| normal | 40525 | 2.6962 | 6.4009 | 57.9% | 0.0736 |
| watering | 40522 | 2.9269 | 6.9267 | 57.7% | -0.0182 |

**moisture_band**

| Stratum | Samples | Model MAE | Persistence MAE | Improvement | Bias |
|---|---:|---:|---:|---:|---:|
| <20 | 14389 | 0.9945 | 3.7884 | 73.8% | 0.0007 |
| 20-70 | 179174 | 3.1321 | 7.3052 | 57.1% | 0.0611 |
| 70-85 | 8505 | 2.7226 | 9.7241 | 72.0% | 0.5039 |
| >=85 | 554 | 2.4827 | 7.9197 | 68.7% | -0.4191 |

**pump_state**

| Stratum | Samples | Model MAE | Persistence MAE | Improvement | Bias |
|---|---:|---:|---:|---:|---:|
| off | 169308 | 2.4126 | 7.235 | 66.6% | 0.0043 |
| on | 33314 | 5.7502 | 6.7707 | 15.1% | 0.4288 |

**pump_just_switched_(<=5min)**

| Stratum | Samples | Model MAE | Persistence MAE | Improvement | Bias |
|---|---:|---:|---:|---:|---:|
| yes | 33807 | 4.432 | 6.6329 | 33.2% | 0.1727 |
| no | 168815 | 2.6668 | 7.264 | 63.3% | 0.0543 |

**soil_temperature_c**

| Stratum | Samples | Model MAE | Persistence MAE | Improvement | Bias |
|---|---:|---:|---:|---:|---:|
| <15 | 40348 | 2.9579 | 7.4344 | 60.2% | 0.1136 |
| 15-25 | 73015 | 2.9532 | 7.2977 | 59.5% | -0.0881 |
| 25-35 | 67023 | 2.9377 | 6.9053 | 57.5% | 0.1435 |
| >=35 | 22236 | 3.0655 | 6.9657 | 56.0% | 0.3256 |

**evaporation_class**

| Stratum | Samples | Model MAE | Persistence MAE | Improvement | Bias |
|---|---:|---:|---:|---:|---:|
| slow | 55106 | 1.6806 | 4.5669 | 63.2% | -0.4015 |
| medium | 66873 | 2.6444 | 8.0062 | 67.0% | 0.0447 |
| fast | 80643 | 4.0993 | 8.227 | 50.2% | 0.4234 |

**watering_gain_class**

| Stratum | Samples | Model MAE | Persistence MAE | Improvement | Bias |
|---|---:|---:|---:|---:|---:|
| low | 68902 | 2.9513 | 5.2707 | 44.0% | 0.8416 |
| medium | 66856 | 3.035 | 7.362 | 58.8% | 0.1298 |
| high | 66864 | 2.8979 | 8.901 | 67.4% | -0.7726 |

**sensor_noise_pct**

| Stratum | Samples | Model MAE | Persistence MAE | Improvement | Bias |
|---|---:|---:|---:|---:|---:|
| 0.0 | 50656 | 2.7533 | 7.345 | 62.5% | -0.06 |
| 0.05 | 50657 | 2.7188 | 6.9937 | 61.1% | 0.2725 |
| 0.15 | 50656 | 2.8979 | 7.1438 | 59.4% | 0.0415 |
| 0.4 | 50653 | 3.4752 | 7.1523 | 51.4% | 0.0423 |

**profile_start_threshold**

| Stratum | Samples | Model MAE | Persistence MAE | Improvement | Bias |
|---|---:|---:|---:|---:|---:|
| <25 | 50653 | 2.9287 | 7.3586 | 60.2% | 0.034 |
| 25-40 | 77409 | 2.7984 | 7.1024 | 60.6% | 0.0796 |
| >=40 | 74560 | 3.1526 | 7.0813 | 55.5% | 0.0956 |

**profile_hysteresis_gap**

| Stratum | Samples | Model MAE | Persistence MAE | Improvement | Bias |
|---|---:|---:|---:|---:|---:|
| <25 | 69304 | 2.5189 | 6.1331 | 58.9% | 0.0457 |
| 25-35 | 62009 | 2.9694 | 7.3027 | 59.3% | 0.1467 |
| >=35 | 71309 | 3.3843 | 8.0302 | 57.9% | 0.0385 |

## Threshold Timing Error

Predicted crossing = first instant the piecewise-linear path (now, +15, +30, +60 min) reaches the threshold. Actual crossing = first observed reading at or beyond it within 60 minutes. Baseline = the current 5-minute rate of change continued.

**start threshold** (pump OFF and moisture above start)

| | Samples | Actual crossings | Precision | Recall | F1 | Median abs timing error (min) | Within 5 min | Within 10 min |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| model | 151084 | 102125 | 1.0 | 0.0261 | 0.0509 | 41.051 | 0.0109 | 0.0255 |
| linear_trend_baseline | 151084 | 102125 | 0.9651 | 0.8716 | 0.916 | 1.016 | 0.8472 | 0.9342 |

**stop threshold** (pump ON and moisture below stop)

| | Samples | Actual crossings | Precision | Recall | F1 | Median abs timing error (min) | Within 5 min | Within 10 min |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| model | 32415 | 9903 | 1.0 | 0.0017 | 0.0034 | 7.451 | 0.0588 | 0.8824 |
| linear_trend_baseline | 32415 | 9903 | 0.3618 | 0.9096 | 0.5177 | 1.474 | 0.8107 | 0.9025 |

## Input robustness (artifact loader)

88 of 88 invalid inputs refused with `InputError`; 14 of 14 valid boundary inputs produced a forecast in 0-100.
 Before the stage 07 hardening of `artifact.py` the loader refused 74 of 88 and wrongly produced forecasts for: thresholds outside 0-100; soil_temperature_c far outside schema range (500); soil_temperature_c below schema range (-90); pump_state not 0/1 (2); pump_state not 0/1 (0.5); no_watering_in_history not 0/1; pump_state_duration_censored not 0/1; negative minutes_since_last_watering; negative pump_state_duration_min; moisture_change_5m impossible (+1e6); moisture_change_15m impossible (-1e6); moisture_rate_5m impossible (1e6); moisture change larger than 100 points; soil_moisture_pct is a boolean.

## Temperature sensitivity (informational counterfactual, 30 min)

Mean change of the forecast when only the soil temperature is shifted: -10C: -0.0017, -5C: -0.0070, +5C: -0.0032, +10C: -0.0092 moisture points. The model is almost insensitive to temperature although the simulator makes drying faster above 25 C (evaporation factor 1 + (T - 25) / 50). The recent rate-of-change features already carry that effect, and the temperature strata show no degradation (see the soil_temperature_c table). Temperature also drifts inside each experiment (a daily-like cycle of a few degrees, mean range about 6 C), so ordinary temperature change is covered; large abrupt jumps are not.

Batch predictions equal `Forecaster.predict` (max difference 0.0005 points).

## Not covered

- Real sensor data (plan 9.2, rule 9). Everything above is simulator data.
- Created: 2026-12-03T22:05:24Z
