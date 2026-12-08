# Stage 06: Model training

**Status:** done. Model `soil_moisture_forecaster-1.0.0` in `03_ai/models/soil_moisture_forecaster/1.0.0/`.
**Evidence:** `03_ai/tests` (25 tests), `03_ai/reports/stage06/COMPARISON.md`, `03_ai/models/.../EVALUATION_REPORT.md`.

## Decisions taken (yours)
2000 experiments; measurement noise model; compare the 11 base features (A) against A + threshold distances (B) and keep the better.

## Folder change
The previous model folder was renamed `03_ai` -> `03_ai_legacy` ("legacy" is the standard term for the superseded production model). The new model lives in a new `03_ai`.
The backend (`config.py`, test helpers, docs) points to `03_ai_legacy` and keeps working (full backend suite passes) until stage 09.

## Comparison (validation split only; plan rule 8)
Candidates required by the plan: persistence, Ridge, random forest, gradient boosting (scikit-learn's histogram implementation on all rows, plus the classic
implementation as a cross-check), each on both feature sets and all three horizons, with small hyper-parameter grids and several seeds.
The selection rule was written into the code before the runs: the model must beat persistence with a 95 % interval above zero at every horizon; among candidates
within 1 % of the best mean validation MAE the simplest wins.

| | MAE 15 / 30 / 60 min (validation) |
|---|---|
| Persistence | 5.44 / 6.94 / 8.08 |
| Ridge, A | 4.84 / 6.34 / 7.51 |
| Gradient boosting, A | 4.26 / 5.70 / 6.79 |
| Random forest, A | 4.22 / 5.66 / 6.80 |
| Gradient boosting, B | 2.17 / 3.15 / 4.55 |
| **Random forest, B (chosen)** | **2.17 / 3.08 / 4.35** |

Feature set B wins clearly (about 45 % lower error for tree models), so the threshold distances are now part of the model contract (feature contract 1.0 of the dataset kept
the raw thresholds as metadata; the model contract adds two derived inputs). Random forest is 3 % better than gradient boosting, more than the 1 % margin, so the rule picks it.
Cost: a 37 MB model and slower inference than boosting; acceptable for one forecast per evaluation, and the choice can be revisited if inference time matters on the target machine.

## Test result (used once, after the choice was frozen)
Test MAE 2.06 / 3.10 / 4.46 against persistence 5.57 / 7.45 / 8.40: 63 % / 58 % / 47 % better, intervals well above 10 %, test within 5 % of validation (no overfit),
bias -0.05 / -0.11 / -0.36 (slightly under-forecasts moisture at longer horizons). All four acceptance criteria passed.

## Weaknesses to carry into stage 07
1. While the pump is on, the 30-minute MAE is 6.44 against 2.42 while off (only 14 % better than persistence).
2. Moisture at or above 85 % is rare; at 60 minutes the error there is 8.7 on 515 test samples, too few to conclude. The earlier validation figure (low error at 85 %+, 30 min) and this one disagree, so treat that range as unproven.
3. Part of the threshold gain is learning the simulator's pump rule.
4. Everything is simulator data.
Stage 07 still has to cover: Threshold Timing Error, robustness to missing and invalid inputs at integration level, temperature changes, profile changes, rate changes.

## Artifact safety
The artifact loads only if its SHA-256 matches the contract and the scikit-learn major.minor matches; inputs that are missing, null, NaN, infinite or out of range raise instead of producing a forecast; a version folder is never overwritten; the test split can be evaluated once per version.
