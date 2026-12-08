# Stage 06 model comparison (validation split only)

Dataset `dataset-1.0.0`. The test split was not loaded by any step of this comparison.

## Rule fixed before the runs

- **metric**: mean validation MAE over the horizons 15, 30 and 60 minutes (mean over seeds)
- **must_beat_persistence**: the 95 % cluster-bootstrap interval of the relative MAE improvement must be above 0 at every horizon
- **equivalence_margin**: 0.01
- **tie_break**: among candidates within 1 % (relative) of the best MAE choose the simplest: feature set A before B, then ridge < gradient boosting < random forest
- **test_split**: not used for any selection step

Persistence baseline on validation: MAE 15 / 30 / 60 min = 5.4449 / 6.9447 / 8.0804 (mean 6.8233).

## Candidates (sorted by mean validation MAE)

| Algorithm | Feature set | MAE 15 | MAE 30 | MAE 60 | Mean MAE | Improvement vs persistence (15/30/60) | Seed std (30 min) | Beats persistence reliably |
|---|---|---:|---:|---:|---:|---|---:|---|
| random forest | B_threshold_margins | 2.1695 | 3.0756 | 4.3473 | 3.1975 | 60.1% / 55.7% / 46.2% | 0.0017 | yes |
| gradient boosting | B_threshold_margins | 2.1723 | 3.1514 | 4.554 | 3.2926 | 60.1% / 54.6% / 43.5% | 0.0041 | yes |
| gradient boosting classic | B_threshold_margins | 2.2551 | 3.2897 | 4.6239 | 3.3896 | 58.6% / 52.6% / 42.8% | 0.0 | yes |
| random forest | A_base | 4.2237 | 5.6629 | 6.7957 | 5.5608 | 22.5% / 18.4% / 15.9% | 0.0009 | yes |
| gradient boosting | A_base | 4.2578 | 5.7031 | 6.7935 | 5.5848 | 22.0% / 17.9% / 16.0% | 0.0031 | yes |
| gradient boosting classic | A_base | 4.2825 | 5.7306 | 6.8018 | 5.605 | 21.3% / 17.5% / 15.8% | 0.0039 | yes |
| ridge | B_threshold_margins | 4.8091 | 6.2391 | 7.4062 | 6.1515 | 11.7% / 10.2% / 8.3% | 0.0 | yes |
| ridge | A_base | 4.8406 | 6.3351 | 7.51 | 6.2286 | 11.1% / 8.8% / 7.1% | 0.0 | yes |

## Result

**Chosen: random forest with feature set B_threshold_margins** (mean validation MAE 3.1975).
Best by MAE: random_forest / B_threshold_margins. Candidates within the 1 % margin: random_forest / B_threshold_margins.

## Reading the table

- Feature set B (distance of the moisture to the profile's start and stop thresholds) cuts the error by about 45 % for the tree models; Ridge barely benefits because a linear model cannot represent the start/stop switching.
- Hyper-parameters matter little (validation MAE within about 0.1 across each grid), and the grids' best points are interior, so the result is not limited by the search range (exception: classic gradient boosting, best at the largest depth tried; it is only a cross-check trained on every 10th row).
- Random forest (every 10th row) edges histogram gradient boosting (all rows) by about 3 %; both are far ahead of Ridge and persistence.
- Part of the gain from the thresholds is the model learning the simulator's pump rule (start below the start threshold, stop at the stop threshold). That is valid only while the real controller uses the same kind of rule.
