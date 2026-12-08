# Stage 09: Backend integration

**Status:** implemented. Verified here: 134 backend service tests plus 27 AI-package tests pass (list below). **Not run here (missing `fastapi`, `paho-mqtt`, `pydantic`, `pytest` in the build sandbox):** the API, ingestion and end-to-end test files. They were updated to the new interfaces but have not been executed; running them is stage 10.

## Roles (plan change 001, sections 2 and 5)
| Part | Responsibility |
|---|---|
| AI (`03_ai`, `AiService`) | predictions and recommendations only. It has no pump, MQTT or controller access (a test checks the source). |
| Backend rule-based layer (`DecisionEngine`) | detects the ACTUAL start/stop threshold events from sensor readings, raises events/notifications, and in AUTO decides the pump request after the rules. |
| `PumpController` | the only component that sends pump commands; applies every safety rule (freshness, profile limits, min-off time, max runtime, daily cap, emergency stop, confirmation, retries). |

### Behaviour per mode
- **AUTO (rule-based):** the pump is requested ON when a fresh reading is at or below `moisture_start_pct` and the pump is OFF; requested OFF when the pump is ON and the reading is at or above `moisture_stop_pct`. The controller may still refuse (recorded). AUTO works with the AI switched off: AI availability is no longer an AUTO blocker, and the old confidence threshold no longer gates anything (the `ai_confidence_threshold` setting was removed).
- **MANUAL:** nothing is executed automatically. At the actual thresholds the user gets the `WATERING_REQUIRED` / `STOP_WATERING` notice (with the deadline logic that already existed) and decides through the pump API. Accepting a `WATERING_REQUIRED` or `STOP_WATERING` recommendation is the user's own command (`USER` source).
- **Manual Assist:** unchanged, optional and independent of ordinary MANUAL, with its own settings and rules; it is never mixed with MANUAL and only acts through the controller.
- **AI settings:** two on/off switches only, `ai_enabled` and `ai_early_warning_enabled` (dependent on the first); see `../AI_SETTINGS_AND_NOTIFICATIONS.md`.
- **Both modes:** the AI may add `WATERING_REQUIRED_SOON` as an advisory notice. Accepting it only acknowledges it; a prediction never becomes a pump command.

## What changed
| Area | Change |
|---|---|
| `services/ai_service.py` | rewritten: loads and verifies both models, keeps 20 minutes of valid readings plus the whole pump history per device (so live features equal training features), returns an `Assessment` (prediction + recommendation); any failure degrades to `INSUFFICIENT_DATA`, never raises. |
| `services/decision_engine.py` | AUTO is rule-based; one AI assessment per accepted reading in both modes; de-duplicated persistence; `WATERING_SOON` notice opened/closed automatically; `AI_UNAVAILABLE` notice is informational only. |
| `services/ai_recommendations.py` | stores the new recommendation types in the existing table: `predicted_class` = type, `confidence` = P(within 30 min), `trace_json` = full recommendation, cycle key and features. No schema change. `find_in_cycle` implements the de-duplication. |
| `services/alert_service.py` | new notice type `WATERING_SOON`. |
| `services/mode_manager.py`, `health_components.py` | AUTO readiness ignores the AI; an AI outage shows as "degraded", never "down". |
| `config.py` | AI source and models now point to `03_ai/` (the legacy folder is no longer used). |
| API | `GET /api/ai/status` (models, policy, notices), **new** `GET /api/ai/forecast` (latest prediction + recommendation per device), recommendations and `respond` as before; **removed** `/api/ai/context` (the old model needed operator-entered inputs); `GET/PATCH /api/settings` now carry the two AI switches. |
| tests | `test_ai.py` rewritten (13), `test_decision_engine.py` updated (+ new cases, 40), new `test_ai_closed_loop.py` (real models, 2), API/end-to-end/simulator/schema tests updated to the new interface. |

### API payload: `GET /api/ai/forecast`
`forecast.recommendation` holds `type`, `is_actual_event`, `reason`, `reliability`, `time_to_start {p10_min, p50_min, p90_min, upper_is_capped}`, `watering_need_probability {"15","30","60"}`, `moisture_forecast {"15","30","60"}` (null while the pump runs), `forecast_notice`, `prototype_notice`, `model_versions`; `forecast.ai_status` is `ok | unavailable | insufficient_data | error`. `notices` repeats the two texts for the UI.

## Frontend requirements (keep the Dashboard simple; details stay in this documentation)
1. Next to the moisture forecast show: **"The forecast assumes the pump will not run during the next period."**
2. Show a short, non-technical prototype notice: **"Prototype based on simulated data; not validated under real agricultural conditions."**
3. Time to the start threshold: show the expected time with its range (e.g. "about 24 min, range 18-30 min"); when `upper_is_capped` show "240 min or more". Treat ranges more than about 2 hours ahead as rough (they are the least reliable).
4. Show the 15/30/60-minute probabilities as a plain likelihood, not as a promise.
5. `WATERING_REQUIRED_SOON` is a prediction notice; `WATERING_REQUIRED` and `STOP_WATERING` are real events (`is_actual_event`). Style them differently so users do not mistake a forecast for a real event.
6. When `ai_status` is not `ok` or the type is `INSUFFICIENT_DATA`, show "prediction unavailable"; the thresholds, AUTO and the controls still work.
7. While the pump runs, hide the time-to-start and the moisture forecast (they do not apply).

## Behaviour notes and limits
- After a Backend restart the live history restarts: for about 15 minutes there is no prediction (`insufficient_history`), and the first features carry the "history unknown" flags that training also contains. Seeding the history from the database is future work.
- Readings spaced irregularly beyond 1.5x the usual interval fail the lookback tolerance and yield no prediction rather than a guess.
- Recommendations are de-duplicated per watering cycle (`controller.cycle_key`); a new cycle allows new recommendations.
- All model quality statements come from simulator data; see `STAGE_06B_07B_NEW_TASK_MODELS.md`.

## Verified in this environment
`test_ai` 13, `test_decision_engine` 40, `test_ai_closed_loop` 2, `test_pump_controller` 35, `test_event_log_and_lineage` 14, `test_database_manager` 17, `test_maintenance` 5, `test_raw_database_manager` 5, `test_hardware_docs` 3; AI package: stage 07 (13), stage 08 (11), runtime features (3). The closed-loop test runs the real models with the real controller: the warning arrives at least 8 minutes before the threshold, AUTO acts only at the actual thresholds, exactly one recommendation per type per cycle, MANUAL never commands the pump.

## For stage 10 (your testing)
Run the whole backend suite with `pytest` (it includes the API, subscriber and end-to-end files that could not run here), check `GET /api/ai/forecast` against a live or simulated station for at least a drying and a watering cycle, and confirm the Dashboard texts above.
