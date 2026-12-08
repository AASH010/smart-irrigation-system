# Plan change 001: AI tasks redefined after the stage 07 evaluation

**Status:** approved by the project owner (design and the implementation choices of section 4) and implemented in stages 05b-09.
**Trigger:** stage 07 showed that time-to-threshold and watering need cannot be derived from the 15/30/60-minute moisture forecast path (`STAGE_07_MODEL_EVALUATION.md`, finding 2).
**Supersedes:** plan sections 2.1 (tasks), 7.4 (targets), 8 (training), 9 (evaluation) and 10.1 (recommendation outputs) where they conflict with this document. All other sections stay.

## 1. Approved tasks

| # | Task | Role | Definition |
|---|---|---|---|
| 1 | **Time-to-Start-Threshold** | primary AI task | Expected minutes until the soil moisture reaches `moisture_start_pct`, only while the pump is OFF and the moisture is above the threshold. Output: expected time plus an **uncertainty range**. No user-set horizon. Refreshed with every new telemetry reading. Not applicable once irrigation has started. |
| 2 | **Moisture Forecasting** | optional supporting task | Moisture at +15, +30 and +60 minutes **assuming the pump stays OFF** for the whole period. Independent from task 1; the forecast path is never used to compute the time to the threshold. |
| 3 | **Watering Need Prediction** | derived from task 1 | Probability that the start threshold is reached within 15, 30 and 60 minutes, computed from the predicted time distribution. The probabilities must be calibrated and evaluated; if the derived method is not reliable, an independent model is studied and compared with the derived one. |

Task 2 requires real changes to dataset generation, target definitions, training and evaluation so that "pump stays OFF" is true of the targets, not only of the description shown in the Dashboard.

## 2. Actual threshold events and pump control (unchanged authority)
- Reaching `moisture_start_pct` or `moisture_stop_pct` is an **actual event detected from sensor readings by the Backend rule-based layer**, never an AI prediction.
- Start threshold: the Backend raises an event and a Dashboard notification. AUTO: the rule-based decision engine decides whether to start the pump after all safety checks. MANUAL: the user is notified and recommended; the pump is never started automatically because of the reading.
- Stop threshold: the Backend raises an event and notification. AUTO: the rule-based controller stops the pump when the stop conditions hold. MANUAL: the user is notified and keeps the decision; no automatic stop is forced by MANUAL mode itself.
- Manual Assist stays an optional, independent behaviour with its own rules and settings; it is not mixed with ordinary MANUAL.
- The AI produces predictions and recommendations only. It never sends MQTT commands and never bypasses the protection layer.

## 3. Evidence that the data supports task 1 (measured on the stage 05 raw run, 2000 experiments)
- Eligible samples (pump OFF, moisture above start): 701,828.
- Pump started before the start threshold was reached: **0 %**. The observed time to the threshold is therefore exactly "time to the threshold while the pump stays OFF".
- Observed time to the threshold: <=15 min 186k; 15-30 min 128k; 30-60 min 131k; 60-120 min 96k; 120-240 min 57k; 240-480 min 16k.
- Never reached before the experiment ended (right-censored): 12.6 % overall (4.6 % in `drying`, 13-16 % in the other scenarios).
- Task 2 cannot use the existing closed-loop trajectories alone: when the real pump starts inside the horizon, the "pump stays OFF" value is not observed.

## 4. Implementation proposal (needs approval)
1. **Dataset v2 (stage 05 repeated, new version, 1.0.0 untouched).** Time-to-start target from the raw run with a 240-minute cap: a sample is labelled with the observed time, or `>= 240` when the threshold is not reached within 240 minutes and the experiment lasts at least that long; samples whose experiment ends before 240 minutes without reaching the threshold are excluded as censored (the bias this causes is measured and documented). For task 2 a new training-only scenario `no_irrigation` is added to the **separate dataset simulator** (pump driver disabled, varied start moistures, all matrix variations kept), so every target is a true pump-OFF value. The main simulator is not modified (rule 2).
2. **Task 1 model:** quantile regression (P10, P50, P90 of the time to the threshold; plain gradient boosting, same stack as stage 06). Baselines to beat: the linear-trend estimate (stage 07: median error 1.0 min on the start threshold) and a constant. Selection on validation only; evaluation once on a fresh holdout.
3. **Task 3:** the predicted quantiles define a distribution of the time to the threshold; P(reached within 15/30/60 min) is read from it and calibrated on validation (reliability curve, Brier score, calibration error). Compared with the trend baseline. If calibration fails, an independent classifier per horizon is trained and compared.
4. **Task 2:** retrained on pump-OFF targets from `no_irrigation` plus the pump-OFF windows of the existing scenarios in which no pump start occurs inside the horizon; scope = pump OFF at prediction time. Persistence stays the baseline.
5. **Order (plan rule 1, nothing skipped):** 05b dataset v2 -> 06b training -> 07b evaluation (including interval coverage and probability calibration) -> 08 recommendation engine on the new outputs -> 09 backend integration -> 10 end-to-end.

## 5. Documentation obligations (to be written in the AI documentation, English)
Task definitions with inputs and outputs; time-to-start definition, uncertainty range and refresh; the no-irrigation assumption and the matching dataset/target changes; relation between task 1 and task 3 and how probabilities are computed and calibrated; results are **simulator-based prototype results, not field-validated**; Frontend requirements (a short notice beside the moisture forecast: "The forecast assumes the pump will not run during the next period.", plus a simple prototype/simulated-data notice, with technical detail kept in the documentation); separation of AI prediction, actual threshold events and rule-based pump control; behaviour of AUTO, MANUAL and Manual Assist with the Backend as the authority for control and safety. Improving the simulator, widening the experiment matrix with realistic soil, drying/watering-rate and environment variation, and testing on real sensor data may improve accuracy, but any improvement must be shown by evaluation.
