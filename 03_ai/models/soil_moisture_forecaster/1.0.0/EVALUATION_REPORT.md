# Evaluation report: soil_moisture_forecaster-1.0.0

Test split of dataset `dataset-1.0.0`: 162,093 samples from 400 experiments the model never saw. The test split was used once, after the model was chosen on validation data.

**Verdict: ACCEPTED for integration as a simulator-validated forecaster; real-sensor validation is still required**

## Acceptance criteria (fixed before the test run)

| Criterion | Rule | Result |
|---|---|---|
| meaningful_improvement | 95 % interval of the relative MAE improvement over persistence is above 10 % at every horizon | pass |
| no_validation_overfit | test MAE is within 10 % (relative) of the validation MAE at every horizon | pass |
| no_weak_segment | in every scenario, moisture band and pump state with at least 200 test samples the model beats persistence | pass |
| low_bias | absolute overall forecast bias is below 0.5 moisture percentage points at every horizon | pass |

## Overall results

| Horizon | Model MAE | Persistence MAE | Improvement (95 % interval) | Model RMSE | Persistence RMSE | Bias | Validation MAE |
|---:|---:|---:|---|---:|---:|---:|---:|
| 15 min | 2.0622 | 5.5682 | 63.0% (61.3% to 64.5%) | 3.8559 | 7.7324 | -0.0473 | 2.1695 |
| 30 min | 3.1026 | 7.4514 | 58.4% (56.2% to 60.3%) | 5.4032 | 10.1088 | -0.1109 | 3.0756 |
| 60 min | 4.4564 | 8.4048 | 47.0% (44.2% to 49.7%) | 7.3498 | 11.5056 | -0.3579 | 4.3473 |

Bias = mean(prediction - actual) in moisture percentage points; negative means the model under-forecasts moisture. Intervals come from resampling whole experiments.

## By scenario

| Segment | Samples | MAE 15 min | MAE 30 min | MAE 60 min | Persistence MAE 30 min |
|---|---:|---:|---:|---:|---:|
| auto_recommend_off | 32,419 | 1.8945 | 3.0199 | 4.4152 | 7.2349 |
| auto_recommend_on | 32,421 | 1.9502 | 2.795 | 3.8742 | 6.6175 |
| drying | 32,421 | 2.5454 | 3.776 | 5.3544 | 8.9265 |
| normal | 32,408 | 1.9225 | 2.9282 | 4.2882 | 7.1546 |
| watering | 32,424 | 1.9981 | 2.9939 | 4.3498 | 7.3232 |

## By current moisture band (%)

| Segment | Samples | MAE 15 min | MAE 30 min | MAE 60 min | Persistence MAE 30 min |
|---|---:|---:|---:|---:|---:|
| <20 | 11,784 | 1.0537 | 1.0564 | 1.4684 | 4.189 |
| 20-70 | 141,888 | 2.1708 | 3.2776 | 4.6814 | 7.5724 |
| 70-85 | 7,906 | 1.6169 | 2.9317 | 4.5965 | 9.8006 |
| >=85 | 515 | 2.0514 | 4.3374 | 8.6802 | 12.7021 |

## By pump state (0 = off, 1 = on)

| Segment | Samples | MAE 15 min | MAE 30 min | MAE 60 min | Persistence MAE 30 min |
|---|---:|---:|---:|---:|---:|
| 0 | 134,519 | 1.4193 | 2.4194 | 4.0025 | 7.4399 |
| 1 | 27,574 | 5.1985 | 6.4356 | 6.6704 | 7.5075 |

## Not covered by this report

- Threshold Timing Error (needs the forecast path from stage 08)
- invalid/missing input handling tests (stage 07)
- real sensor data
