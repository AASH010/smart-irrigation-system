# Stage 02: Plant Profile Audit

**Status:** done and verified. **Contract:** `plant_profile_contract.json` (version 1.0).
**Evidence:** `tests/test_plan_stage02_profile_contract.py` (33 tests against the real backend code, not a paper review).

## Decision per field (master plan section 4)

| Field | Approved role | Verified behaviour |
|---|---|---|
| `name` | label | 1 to 80 characters |
| `plant_type`, `growth_stage`, `soil_type`, `growing_context`, `notes` | descriptive metadata only | at most 500 characters; a test shows they do not change `effective_limits`; neither the controller nor the AI reads them |
| `moisture_start_pct` | core threshold (decision layer, time-to-threshold) | 0 < value < 100 |
| `moisture_stop_pct` | core threshold (stop timing) | start < value <= 100 (equal is rejected) |
| `sensor_freshness_s`, `max_runtime_s`, `min_off_s` | protection limits | whole seconds up to 86400 (freshness at least 5) |
| `daily_cap_s` | optional protection limit | at least `max_runtime_s`; stays `null`, never becomes 0 |
| `manual_assist_start_grace_s`, `manual_assist_stop_grace_s` | Manual Assist grace periods | 1 to 86400 |
| `source`, `profile_id`, `version` | version tracking | every save is a new immutable version; `source` is `default`, `user` or `ai_suggested` |

## Review items required by the plan

| Item | Result |
|---|---|
| Field validity | 18 rejection cases (NaN, text instead of number, booleans, fractional seconds, length limits, unknown field) and accepted boundary cases |
| Moisture threshold order | `stop <= start` is rejected |
| Completeness before AUTO | `auto_readiness()` returns `plant_profile_missing` until a valid profile is saved; an incomplete save fails and creates nothing; the database enforces `NOT NULL` on the core fields |
| Profile version used is preserved | old versions never change; every change is recorded in `system_events` with old and new values and the changed fields |
| Experimental vs real values | dataset generation leaves `plant_profiles` and the active profile untouched (test); generator code does not import the backend database or `settings_service` (AST check); experiment profiles are named `sim-profile-NNNN` |
| Descriptive fields do not affect controller or AI | not assumed; shown by test that they currently have no effect |

## `ai_forecast_horizon_minutes` (REMOVED by plan change 001)

> The setting no longer exists: the moisture forecast has fixed 15/30/60-minute horizons and the AI has two on/off settings only (`AI_SETTINGS_AND_NOTIFICATIONS.md`). The text below is kept as history.

Added to `services/settings_service.py` as a **general AI setting** (a `system_settings` key), **not a plant-profile field**
(a test shows the profile rejects it as an unknown field).

* Allowed values, provisional: 15, 30, 60 minutes. Default: 30. Confirmed against the telemetry rate in stage 03.
* Whole numbers only; other values, booleans, text and NaN are rejected and leave the stored value unchanged.
* A corrupt stored value falls back to the default. Every change is written to the event log.
* It changes neither the telemetry publishing interval nor any timestamp nor the Manual Assist grace periods.
* No API route yet; exposing it belongs to stage 09 (backend integration).

## Open notes (they do not block the next stages)

1. The backend still carries the two old model inputs `soil_humidity` and `time` (`AI_CONTEXT_KEYS`, `/api/ai/context`). The plan removes them; that happens in stage 09 together with the new model, so the current model is not broken before a replacement exists.
2. "Complete profile before AUTO" currently means "a valid profile exists"; the descriptive fields are optional by design.
3. Protection-limit values must come from real tests by the user. The values the simulator uses for experiments are not recommendations.
