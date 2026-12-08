# Stage 08: Recommendation engine

**Status:** done and tested (`03_ai/tests/test_stage08_recommendation.py`, 11 tests; policy evaluation `03_ai/reports/stage08/policy_evaluation.json`, also in `reports/stage07b/EVALUATION_V2.md`).
**Code:** `03_ai/src/irrigation_ai/recommendation.py`: a pure function with no I/O and no pump access.

## Principle (plan change 001, section 2)
Reaching `moisture_start_pct` or `moisture_stop_pct` is an **actual event detected from the sensor reading by the Backend rules**. The engine receives it as an input (`start_reached`, `stop_reached`); the AI never produces it. The AI only contributes predictions, and the engine turns facts + predictions into one recommendation. Nothing here sends a command.

## Recommendation types
| Type | Source | When |
|---|---|---|
| `WATERING_REQUIRED_SOON` | AI (proactive, advisory) | pump OFF, P(start threshold within 30 min) >= 0.6 and the prediction is reliable |
| `WATERING_REQUIRED` | actual event | pump OFF and moisture at or below the start threshold |
| `STOP_WATERING` | actual event | pump ON and moisture at or above the stop threshold |
| `NO_ACTION` | - | watering in progress, or the threshold is not expected soon |
| `INSUFFICIENT_DATA` | - | sensor data stale/invalid, no AI prediction (unavailable, short history, error), or an unreliable prediction |

Precedence: stale data > actual stop > actual start > pump running > AI problem > unreliable prediction > SOON > NO_ACTION. Actual events never wait for the AI. There is **no `STOP_WATERING_SOON`**: no validated stop-side model exists (listed as future work).

## Reliability rule (a proactive alert needs a trustworthy prediction)
The prediction counts as reliable when no input is outside the training range and the range width P90 - P10 is at most max(30 min, 0.5 x P50). Otherwise the engine returns `INSUFFICIENT_DATA` with the reasons. These policy values are defaults chosen before looking at results and are configurable (`EngineConfig`).

## Evaluation of the SOON policy on the independent holdout (simulator)
On the holdout, 90.7 % of samples are judged reliable and 44.9 % of samples alert. Alerts issued when the threshold is within 30 minutes: 92.5 % recall; 99.97 % of alerts are followed by the threshold within 60 minutes; of 3,672 real threshold events 99.97 % had an earlier alert, 84 % with at least 10 minutes of notice, median notice 24 minutes. These are simulator figures.

## What every recommendation carries
Type, `is_actual_event`, reason code and text, reliability and notes, time-to-start range (P10/P50/P90, capped flag), probabilities for 15/30/60 min, the no-irrigation moisture forecast with its notice ("The forecast assumes the pump will not run during the next period."), model versions, the simulator-data note and the prototype notice.

## De-duplication (plan 10.3, implemented in stage 09)
One stored recommendation per (type, watering cycle); `NO_ACTION` is never stored; `INSUFFICIENT_DATA` is stored again only when its reason changes; a new cycle (a pump start/stop) allows new recommendations.
