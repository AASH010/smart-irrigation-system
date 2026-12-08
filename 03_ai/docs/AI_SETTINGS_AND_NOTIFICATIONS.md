# AI settings and notifications

Applies to the Backend after plan change 001. All AI results come from simulator data (prototype, not field-validated).

## 1. The two kinds of notification

| | Early warning (AI) | Actual-event notices (Backend) |
|---|---|---|
| Alert / recommendation type | `WATERING_SOON` / `WATERING_REQUIRED_SOON` | `WATERING_REQUIRED`, `STOP_WATERING` |
| What it says | "the start threshold is probably coming; expected in about N minutes (range ...)" | "the start (or stop) threshold HAS been reached" |
| Who creates it | the AI predictions, through the recommendation engine | the Backend rule-based layer, from the sensor reading and the plant profile |
| Nature | a prediction, advisory only | a fact |
| Needs the AI | yes | **no** |
| Can start/stop the pump | never | AUTO: the rule-based engine requests it through the PumpController (safety rules apply); MANUAL: never, the user decides |

If the AI is turned off (or fails), the early warning stops and the actual-event notices and all control keep working exactly as before.

Other notices (stale sensor data, pump faults, emergency stop, ...) belong to the Backend and are not affected by any AI setting. `AI_UNAVAILABLE` is an information notice only and never blocks control.

## 2. The AI settings: two on/off switches

| Setting | Default | Meaning |
|---|---|---|
| `ai_enabled` (master) | on | Off: no inference, no time-to-start, no watering-need probabilities, no moisture forecast, no early warning. |
| `ai_early_warning_enabled` (dependent) | on | Off: the AI still produces predictions and the forecast for the Dashboard, but no `WATERING_REQUIRED_SOON` notice or recommendation is created. |

Removed (plan change 001): `ai_forecast_horizon_minutes` (the horizons are fixed at 15/30/60 minutes), `ai_confidence_threshold` (AUTO is rule-based, nothing is gated by AI confidence), `ai_context_features` and `PUT /api/ai/context` (the new models need no operator input). Rows left in the database for them are ignored.

### What happens in every combination

| AI | Early warning | Predictions and forecast | Early warning notice | Actual start/stop notices | AUTO / MANUAL control |
|---|---|---|---|---|---|
| on | on | yes | yes | yes | unchanged |
| on | off | yes | no | yes | unchanged |
| off | on (remembered, inactive) | no | no | yes | unchanged |
| off | off (remembered, inactive) | no | no | yes | unchanged |

Transitions:
- **AI turned off:** an open early-warning notice is closed (reason `disabled_by_user`), an open `AI_UNAVAILABLE` notice is closed, no recommendation is stored (`NO_ACTION` is never stored anyway), `/api/ai/forecast` answers `forecast: null, ai_enabled: false`, and the health check reports the AI as up with a message that the user turned it off (not a fault). Readings are still remembered in memory, so no warm-up is needed when the AI is turned back on.
- **AI turned on:** predictions resume with the next reading; the dependent switch becomes editable again and shows the value it had before.
- **Early warning turned off:** an open early-warning notice is closed with the next reading; the prediction numbers stay available.

## 3. The dependent-setting rule (what the dependent switch does while the AI is off)

When the master switch is off, the early-warning switch **cannot be changed**: it is shown dimmed and unavailable, with a short explanation, and the Backend refuses a change (HTTP 409). Its stored value is **kept** and restored when the AI is turned back on; it is not reset to off.

### What this pattern is called
There is no single trademarked name. It is described as a **dependent setting** (Android's design guidance calls the section "Dependency": the value of one setting controls the availability of others), as **contextual disabling** of controls (child controls are disabled when the parent toggle is off), and visually as a **disabled** or **greyed-out** state. Guidance from those sources, applied here:
- Put the dependent setting directly below the setting it depends on, and say briefly why it is unavailable. Turning the parent switch off disables its dependents.
- Disable rather than hide, and do not wipe the child's stored value when the parent goes off (a GitLab discussion on this exact mistake: turning a parent off reset the children, and the user had to rebuild them).
- Commonly seen in products such as Linear (a main toggle off leaves the remaining options greyed out) and in admin tools where a threshold field is greyed out and non-interactive while its checkbox is off.

References: Android design, "Settings patterns", Dependency (https://developer.android.com/design/ui/mobile/guides/patterns/settings); GitLab issue 207083 (https://gitlab.com/gitlab-org/gitlab/-/issues/207083); Wikimedia Phabricator T427478 (https://phabricator.wikimedia.org/T427478); Linear screenshots catalogue (https://github.com/Danil0v3s/ui-catalogue/wiki/App-Linear-4).

### Frontend specification
1. Show the AI switch first, and the early-warning switch directly under it, indented.
2. Read the state from `GET /api/settings` → `ai`. Use `editable` (not your own logic) to decide whether the control is disabled, and show `disabled_reason` ("Turn on AI to change this setting.") as helper text under it while it is disabled.
3. A disabled control is darker/dimmed, not clickable or focusable-to-change, and exposes the disabled state to assistive technology (`disabled` / `aria-disabled`). Keep the explanation text readable at normal contrast even though the control itself is dimmed.
4. Still show the remembered value (`value`), dimmed. `active` says what the system really does now; do not read the dimmed switch as "active".
5. Turning the AI on re-enables the switch immediately and shows its remembered value. Turning it off dims it without changing it.
6. To change both in one step send them in one request, e.g. `{"ai_enabled": true, "ai_early_warning_enabled": false}`; the Backend applies the master switch first.
7. When the AI is off, hide the AI forecast widgets (or show "AI is off"); the actual start/stop notices stay visible.

## 4. API

`GET /api/settings` (excerpt):
```json
{
  "mode": "MANUAL",
  "ai": {
    "ai_enabled": {"value": false, "editable": true},
    "ai_early_warning_enabled": {
      "value": true, "active": false, "editable": false,
      "depends_on": "ai_enabled", "disabled_reason": "Turn on AI to change this setting."
    }
  }
}
```
When the AI is on: `editable: true`, `disabled_reason: null`, `active` equals `value`.

`PATCH /api/settings` accepts `ai_enabled` and `ai_early_warning_enabled` (strict booleans; anything else is HTTP 422). Changing the early-warning switch while the AI is off returns:
```json
{"code": "setting_disabled_by_dependency", "setting": "ai_early_warning_enabled", "depends_on": "ai_enabled",
 "message": "ai_early_warning_enabled cannot be changed while the AI is off. Turn the AI on first.", "changes": {}}
```
with HTTP 409 and no change. `GET /api/ai/status` also returns the same `settings` block; `GET /api/ai/forecast` returns `{"forecast": null, "ai_enabled": false, ...}` while the AI is off.

Every change is recorded in the event log (`SETTING_CHANGED` with key, old and new value, actor).

## 5. Why 409 and not 422 for the dependency
The value is valid; the request conflicts with the current state of another setting. Clients can therefore tell "fix your input" (422) from "change the master setting first" (409).

## 6. Tests
`tests/test_ai_settings.py` (11): defaults, boolean-only values, dependency refusal, remembered value, view flags, corrupt stored value, removed settings, audit, and the engine behaviour with the AI off (MANUAL notices and AUTO still work, early warning stops, `AI_UNAVAILABLE` closes) and with only the early warning off. `tests/test_api_control.py` has the API version (written, not executed in the build sandbox: no `fastapi`). `03_ai/tests/test_stage08_recommendation.py` covers the two switches in the engine. `tests/test_plan_stage02_profile_contract.py` checks that the AI settings are not profile fields.
