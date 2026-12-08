# Stage 04: Experiment Matrix

**Status:** matrix version 2.0 defined, reproducible and reviewed against two pilot runs. **Needs your approval of the final size** (see the end).
**Evidence:** `tests/test_plan_stage05_dataset_preparation.py` (matrix tests), pilot reports below.

## What every experiment records
`experiment_id`, scenario, simulator configuration, internal profile id and version, `moisture_start_pct` and
`moisture_stop_pct`, seed, start time, end time, duration, valid and rejected message counts, rejection reasons, data source
(`experiments.csv`). The whole matrix has a fingerprint (`matrix_checksum` in the manifest, printable with `--plan-only`
before anything is simulated); the same config and seed always give the same fingerprint.

## The matrix (version 2.0)

| Dimension | Values |
|---|---|
| Scenarios | `normal`, `drying`, `watering`, `auto_recommend_on`, `auto_recommend_off` (fault scenarios are excluded) |
| Evaporation | slow 0.05-0.15, medium 0.15-0.40, fast 0.40-0.90 %/min (`drying` favours fast); cycled |
| Watering gain | low 0.8-2, medium 2-4, high 4-7 %/min; cycled |
| Noise | 0, 0.05, 0.15, 0.40 %; cycled |
| Temperature | 10-38 degC base with a slow wave of up to 6 degC |
| Start threshold / gap | 15-55 % / 15-45 points (stop capped at 95 %) |
| Initial moisture | by scenario; every third `normal` experiment starts anywhere in 5-95 % (rain / very dry); `drying` starts up to stop + 25 % |
| Pump start state | per scenario; alternates in `normal` |
| Protection limits | `max_runtime_s` 300-3600, `min_off_s` 60-300, `daily_cap_s` none-14400, freshness at least 3 x interval |
| Duration / interval | 480 min / 60 s (+-2 s jitter) |

All numbers are simulator experiment values, not agronomic recommendations.

## Pilot review

| | Pilot A (matrix 1.0) | Pilot B (matrix 2.0) |
|---|---|---|
| Experiments, duration | 100 (20 per scenario), 360 min | 200 (40 per scenario), 480 min |
| Samples (train / validation / test) | 18545 / 4276 / 5703 | 52678 / 12156 / 16202 |
| Moisture > 70 % (train samples) | 0.4 % | 5.0 % |
| Moisture < 20 % (train samples) | 1.9 % | 6.0 % |
| Warnings | moisture bands 10-20 and 70-100 nearly empty; validation split unlike train (stop threshold, temperature) | only the 90-100 % band is sparse (0.15 %) |
| Split imbalance score | not measured | 2.55 first candidate, 0.84 chosen |

Pilot B label balance (train): watering need within 15 / 30 / 60 min = 28.7 % / 46.5 % / 68.5 %; start threshold reached in the
observation window 68.5 %, stop threshold 27.0 %; pump ON in 16.3 % of samples; 199 of 200 experiments contain pump
transitions and both a drying and a watering phase.

**Decisions taken because of the pilots**
1. Widen thresholds and initial moisture (above), because version 1.0 almost never saw wet soil or very dry soil.
2. Longer pump runtimes and caps, so more experiments actually reach the stop threshold.
3. 480-minute experiments: the first 15 and last 60 minutes of each run cannot form samples, so longer runs waste less.
4. Split balancing by candidate search (stage 05), after the first pilot showed an unlike validation split.

**Known limitation:** soil above about 85 % moisture is rare, because the pump stops at the stop threshold. The model will be least reliable there; the decision layer (stop recommendation at the threshold) must not depend on forecasts in that range.

## Size decision (yours)

Measured on this machine, whole pipeline (generate + prepare):

| Experiments | Samples (train / validation / test) | Time | Disk (raw + prepared) |
|---:|---|---:|---:|
| 200 | 52,678 / 12,156 / 16,202 | 5 s | 12 + 17 MB |
| 1000 | 263,382 / 60,778 / 81,031 | 26 s | 58 + 83 MB |
| 2000 | 526,729 / 121,553 / 162,093 | 52 s | 115 + 166 MB |

Neither size shows balance warnings besides the sparse 80-100 % bands. Neighbouring samples inside one experiment are highly
correlated, so the number of **experiments** (not samples) is what limits generalisation. **Recommendation: 1000 experiments (200 per
scenario) for the first training round, 2000 if validation scores are still improving with more data.** Both are one command away.
