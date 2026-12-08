# Stage 07b evaluation: plan change 001 models

Models: time-to-start 1.0.0, no-irrigation moisture forecast 1.0.0. **Simulator data only (prototype); nothing here is field-validated.**

Independent holdout: 500 closed-loop experiments (seed 77070) and 150 no-irrigation experiments (seed 77071), 302,667 readings. No holdout seed appears in training or calibration data.

**Verdict: ACCEPTED as a simulator-validated prototype**

## Acceptance criteria (written before the holdout numbers were seen)

| Criterion | Rule | Result |
|---|---|---|
| t1_interval_coverage | the P10-P90 range contains the true time in 72-88 % of eligible holdout samples (nominal 80 %) | pass |
| t1_point_vs_baseline | P50 mean absolute error is not above the best linear-trend baseline, overall and for true times below 60 minutes | pass |
| t1_no_weak_stratum | in every stratum with at least 200 samples the P50 error is not above the best baseline | pass |
| t3_calibration | expected calibration error (10 bins) is at most 0.03 for the 15, 30 and 60 minute probabilities | pass |
| t3_brier_vs_baseline | Brier score of every horizon is below the Brier score of the best trend-baseline yes/no prediction | pass |
| t3_derived_vs_direct | the probabilities derived from the time distribution have a Brier score within 10 % of an independent direct classifier (otherwise the direct classifier is preferred) | pass |
| m_improvement | no-irrigation moisture forecast: 95 % interval of the MAE improvement over persistence is above 10 % at every horizon (no_irrigation holdout) | pass |
| m_vs_trend | no-irrigation moisture forecast MAE is not above the linear-trend extrapolation at any horizon | pass |
| m_bias | absolute bias is below 0.5 moisture points at every horizon | pass |
| m_no_weak_stratum | in every stratum with at least 200 samples the forecast beats persistence, and its absolute bias is below 1.0 | pass |
| m_closed_loop_windows | on closed-loop windows without a pump start the forecast also beats persistence at every horizon | pass |
| input_robustness | every invalid input is refused with InputError; inapplicable states return NOT_APPLICABLE and never a number | pass |

## Task 1: time to the start threshold

Eligible samples (pump OFF, moisture above the start threshold): 169,917; dropped as censored-unknown: 21,530; at the 240-minute cap: 6.2%.

| Measure | Model (P50) | Best trend baseline | n |
|---|---|---|---|
| MAE, all | 5.74 | 24.072 | 169917 |
| MAE, true time 0-30 min | 1.617 | 20.338 | 80567 |
| MAE, true time 0-60 min | 2.461 | 22.621 | 115534 |
| MAE, true time 0-120 min | 3.82 | 23.94 | 142164 |
| MAE, true time 0-241 min | 5.74 | 24.072 | 169917 |

Best baseline: `trend_5m_rate` (all baselines: {'trend_15m_rate': 43.896, 'trend_5m_rate': 24.072}). Improvement over it: 76.1% (95 % interval 74.3% to 78.0%). The trend baselines are simple and weak right after watering, so this percentage overstates the gain against a careful engineer's baseline; the absolute errors are the honest figures.
P10-P90 coverage: 77.4% (nominal 80 %); mean width 17.83 min; median absolute error of P50: 1.307 min.

**scenario**

| Stratum | n | P50 MAE | Baseline MAE | P10-P90 coverage |
|---|---|---|---|---|
| auto_recommend_off | 32836 | 5.596 | 23.462 | 78.5% |
| auto_recommend_on | 28780 | 6.977 | 27.218 | 78.5% |
| drying | 29735 | 2.543 | 22.873 | 78.9% |
| no_irrigation | 18405 | 5.887 | 15.341 | 68.1% |
| normal | 30369 | 5.907 | 27.37 | 78.5% |
| watering | 29792 | 7.634 | 24.936 | 78.2% |

**evaporation_class**

| Stratum | n | P50 MAE | Baseline MAE | P10-P90 coverage |
|---|---|---|---|---|
| slow | 57025 | 10.789 | 25.557 | 71.8% |
| medium | 60473 | 4.248 | 18.927 | 81.4% |
| fast | 52419 | 1.97 | 28.393 | 78.9% |

**sensor_noise_pct**

| Stratum | n | P50 MAE | Baseline MAE | P10-P90 coverage |
|---|---|---|---|---|
| 0.0 | 42581 | 3.019 | 15.756 | 90.9% |
| 0.05 | 42301 | 3.527 | 17.271 | 88.5% |
| 0.15 | 41622 | 5.309 | 24.384 | 76.0% |
| 0.4 | 43413 | 10.98 | 38.558 | 54.7% |

**profile_start_threshold**

| Stratum | n | P50 MAE | Baseline MAE | P10-P90 coverage |
|---|---|---|---|---|
| <25 | 43982 | 5.906 | 23.673 | 78.3% |
| 25-40 | 66038 | 5.636 | 23.932 | 77.2% |
| >=40 | 59897 | 5.734 | 24.521 | 77.0% |

**moisture_band**

| Stratum | n | P50 MAE | Baseline MAE | P10-P90 coverage |
|---|---|---|---|---|
| <35 | 40842 | 3.45 | 18.884 | 80.7% |
| 35-60 | 97770 | 5.736 | 25.306 | 78.8% |
| >=60 | 31305 | 8.741 | 26.99 | 68.8% |

**soil_temperature_c**

| Stratum | n | P50 MAE | Baseline MAE | P10-P90 coverage |
|---|---|---|---|---|
| <15 | 33705 | 4.524 | 21.883 | 82.0% |
| 15-25 | 61597 | 5.904 | 25.502 | 75.8% |
| 25-35 | 57079 | 6.246 | 24.157 | 75.9% |
| >=35 | 17536 | 5.856 | 22.985 | 79.0% |

**recently_watered**

| Stratum | n | P50 MAE | Baseline MAE | P10-P90 coverage |
|---|---|---|---|---|
| <=15min | 42720 | 8.34 | 56.783 | 78.9% |
| >15min_or_never | 127197 | 4.867 | 13.086 | 76.9% |

**true_time_to_start**

| Stratum | n | P50 MAE | Baseline MAE | P10-P90 coverage |
|---|---|---|---|---|
| <30 | 80567 | 1.617 | 20.338 | 79.2% |
| 30-120 | 61597 | 6.701 | 28.651 | 80.9% |
| >=120 | 27753 | 15.576 | 24.753 | 64.4% |

## Task 3: watering-need probabilities (derived from the time distribution, calibrated)

| Horizon | Base rate | Brier | ECE | Best trend baseline Brier | Direct classifier Brier | Direct classifier ECE |
|---|---|---|---|---|---|---|
| 15 min | 0.2822 | 0.0194 | 0.0037 | 0.0513 | 0.0188 | 0.0012 |
| 30 min | 0.4762 | 0.0259 | 0.0033 | 0.0827 | 0.0245 | 0.002 |
| 60 min | 0.6808 | 0.0244 | 0.0019 | 0.1051 | 0.0237 | 0.0026 |

Reliability, 15 minutes:

| Bin | n | Mean predicted | Observed |
|---|---|---|---|
| 0.0-0.1 | 114842 | 0.004 | 0.0041 |
| 0.1-0.2 | 2670 | 0.1445 | 0.1333 |
| 0.2-0.3 | 2380 | 0.2611 | 0.2445 |
| 0.3-0.4 | 707 | 0.3307 | 0.2984 |
| 0.4-0.5 | 973 | 0.4455 | 0.3751 |
| 0.5-0.6 | 1225 | 0.5841 | 0.4922 |
| 0.6-0.7 | 758 | 0.6437 | 0.6003 |
| 0.7-0.8 | 1566 | 0.7777 | 0.7184 |
| 0.8-0.9 | 2417 | 0.8286 | 0.8142 |
| 0.9-1.0 | 42379 | 0.9914 | 0.987 |

Reliability, 30 minutes:

| Bin | n | Mean predicted | Observed |
|---|---|---|---|
| 0.0-0.1 | 80117 | 0.0065 | 0.007 |
| 0.1-0.2 | 2954 | 0.1538 | 0.1693 |
| 0.2-0.3 | 3179 | 0.2702 | 0.2476 |
| 0.3-0.4 | 442 | 0.348 | 0.3778 |
| 0.4-0.5 | 2183 | 0.4205 | 0.4485 |
| 0.5-0.6 | 1517 | 0.5427 | 0.5372 |
| 0.6-0.7 | 1995 | 0.6467 | 0.6366 |
| 0.7-0.8 | 1352 | 0.7419 | 0.6524 |
| 0.8-0.9 | 3856 | 0.857 | 0.8226 |
| 0.9-1.0 | 72322 | 0.9921 | 0.9927 |

Reliability, 60 minutes:

| Bin | n | Mean predicted | Observed |
|---|---|---|---|
| 0.0-0.1 | 46707 | 0.0086 | 0.0097 |
| 0.1-0.2 | 2036 | 0.1428 | 0.1616 |
| 0.2-0.3 | 1868 | 0.2455 | 0.2318 |
| 0.3-0.4 | 318 | 0.3158 | 0.3616 |
| 0.4-0.5 | 1414 | 0.4246 | 0.4236 |
| 0.5-0.6 | 4059 | 0.5733 | 0.5538 |
| 0.6-0.7 | 1225 | 0.6858 | 0.6898 |
| 0.7-0.8 | 588 | 0.7313 | 0.7143 |
| 0.8-0.9 | 6238 | 0.8767 | 0.8631 |
| 0.9-1.0 | 105464 | 0.9941 | 0.9943 |

## Task 2: moisture forecast with the pump staying OFF

**no irrigation runs**

| Horizon | n | Model MAE | Persistence MAE | Linear-trend MAE | Model bias | Improvement vs persistence |
|---|---|---|---|---|---|---|
| 15 min | 67544 | 0.2123 | 1.8292 | 0.2377 | 0.0096 | 88.4% (86.8% to 89.9%) |
| 30 min | 65293 | 0.2979 | 3.4942 | 0.3355 | 0.0206 | 91.5% (90.2% to 92.6%) |
| 60 min | 60783 | 0.4659 | 6.5882 | 0.5348 | 0.0399 | 92.9% (91.9% to 94.0%) |

**closed loop windows without pump start**

| Horizon | n | Model MAE | Persistence MAE | Linear-trend MAE | Model bias | Improvement vs persistence |
|---|---|---|---|---|---|---|
| 15 min | 141880 | 0.5428 | 4.1047 | 3.4067 | 0.0139 | 86.8% (86.0% to 87.6%) |
| 30 min | 106211 | 0.7613 | 6.5351 | 5.3723 | 0.0109 | 88.3% (87.5% to 89.1%) |
| 60 min | 66852 | 1.0604 | 9.5885 | 6.1702 | 0.0194 | 88.9% (88.0% to 89.8%) |

In the pure no-irrigation runs the drying is close to deterministic in the simulator, so a linear trend is already strong; the model's larger advantage is in the closed-loop windows, where the trend must cope with recent watering. Real soils will be less regular.

## Input robustness

122 invalid inputs run on both models; wrongly accepted: none; inapplicable states (pump running, threshold already reached) return NOT_APPLICABLE without a number: True.

## Stage 08 alert policy (WATERING_REQUIRED_SOON) on the same holdout

Policy: alert when P(start threshold within 30 min) >= 0.6 and the prediction is reliable (range width at most max(30.0 min, 0.5 x P50), inputs inside the training range). These values are policy defaults, not tuned on the holdout.

| Measure | Value |
|---|---|
| share of samples judged reliable | 0.907 |
| share of samples that alert | 0.4494 |
| alert recall when the threshold is reached within 30 min | 0.9254 |
| alert precision, threshold reached within 60 min | 0.9997 |
| alert precision, threshold reached within 30 min | 0.9807 |
| alerts where the threshold is not reached within 90 min | 0.0001 |
| real threshold events (episodes) | 3672 |
| episodes with any earlier alert | 0.9997 |
| episodes with at least 10 min notice | 0.844 |
| median notice (min) | 23.98 |

Created: 2026-12-04T08:22:21Z
