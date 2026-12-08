# Stage 04 addendum: dataset size, publishing interval and noise model

Measured with a quick gradient-boosting model (scikit-learn `HistGradientBoosting`, 200 iterations, predicting the change
in moisture) on the **validation** split only (the test split was not touched). This is a data-planning study, not the
stage 06 model: absolute numbers will change with a tuned model, the *trends* are what matter.

## 1. Does the 5 s hardware rate hurt a model trained on 60 s data?

Model trained on a 60 s dataset (400 experiments), evaluated on the **same 100 experiments** simulated at 60 s and at 5 s.

| Noise model | Evaluation data | Samples | MAE 30 min | MAE 60 min | AUC need-30m |
|---|---|---:|---:|---:|---:|
| measurement (realistic) | 60 s | 40,513 | 6.08 | 7.28 | 0.864 |
| measurement | 5 s, all readings | 486,037 | 5.84 | 7.01 | 0.860 |
| measurement | 5 s, every 12th reading (60 s grid) | 40,537 | 5.84 | 7.01 | 0.859 |
| state (main-simulator style) | 60 s | 40,513 | 6.17 | 7.34 | 0.851 |
| state | 5 s, all readings | 486,037 | 6.47 | 7.58 | 0.827 |

* **No degradation with realistic noise.** Features are defined in minutes from real timestamps, so a 5 s stream gives the same feature distribution.
* **Simulator artifact found:** the main simulator adds its noise to the soil state at every step (a random walk). Over one minute the noise moves by 0.42 at 60 s but 1.33 at 5 s (3.2 times more); with measurement noise it is 0.58 and 0.56. So the apparent degradation under the old model is caused by the simulator, not by the interval.
* Added (default unchanged): `noise_model="measurement"` (`--noise-model measurement`): the soil is noise-free, noise is added to the reading, resolution 0.1 % like the firmware. Matrix version is now 2.1. A test pins both behaviours.
* Open point: real sensor noise is unknown. Log about an hour of readings from still soil at 5 s to measure the noise level, resolution and any drift.

## 2. Learning curve (validation, 2000-experiment dataset, 1300 train experiments, 300 validation experiments)

Mean of 3 random subsets per size (1 for the full set). 1000-experiment dataset = 650 train experiments; 2000 = 1300.

| Train experiments | Samples | MAE 30 min | AUC need-30m | MAE 30 min, with threshold distances | AUC, with threshold distances |
|---:|---:|---:|---:|---:|---:|
| 100 | 40,516 | 6.75 | 0.836 | 4.18 | 0.965 |
| 200 | 81,046 | 6.15 | 0.878 | 3.76 | 0.978 |
| 400 | 162,080 | 5.92 | 0.894 | 3.51 | 0.983 |
| **650 (1000-exp dataset)** | 263,357 | 5.84 | 0.901 | 3.41 | 0.986 |
| 1000 | 405,158 | 5.76 | 0.905 | 3.29 | 0.987 |
| **1300 (2000-exp dataset)** | 526,729 | 5.71 | 0.909 | 3.25 | 0.988 |

650 to 1300 train experiments: MAE 30 min improves 2.2 % (4.9 % with threshold distances), AUC +0.008 / +0.002. The curve is flattening
but still improving. 2000 also gives the rare conditions more samples: moisture >= 85 % is 0.43 % of validation samples
(527 samples) at 2000 experiments, about half that at 1000.

## 3. Finding: threshold distances are strongly predictive

The 11 contract features do not include the thresholds. Adding `moisture - start` and `stop - moisture` cuts the 30-minute MAE from 6.08 to 3.33
and raises need-30m AUC from 0.864 to 0.981 (persistence "same as now" scores 7.22). The pump is started and stopped around those thresholds, so
the future path depends on them. Feature contract 1.0 keeps them as metadata (plan 7.3: add only if a test shows a predictive reason, and this test does).
Stage 06 should compare the two feature sets on validation. Caveat: in this data the pump driver is a deterministic hysteresis rule, so part of the gain is
the model learning that rule; that is acceptable only while the real controller uses the same kind of rule.

## 4. Error by moisture band (1300 train experiments, validation)

| Band | Share of validation samples | MAE 30 min (11 features) | MAE 30 min (+ threshold distances) | Persistence |
|---|---:|---:|---:|---:|
| < 20 % | 6.1 % | 3.08 | 1.57 | 4.09 |
| 20-70 % | 89.1 % | 6.04 | 3.41 | 7.05 |
| 70-85 % | 4.4 % | 3.03 | 2.38 | 8.73 |
| >= 85 % | 0.43 % | 2.52 | 2.16 | 6.27 |

**Correction of an earlier statement:** the stage 05 summary said the model would be weaker above about 85 %. The measurement does not show that: high-moisture
samples are simple (pump off, steady evaporation) and the error there is low. The real limitation is **realism**: the simulator's soil physics above 85 % is an
assumption that has not been checked against real soil, and the band has few samples.
