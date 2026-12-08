# Settings and inputs reference

Everything a person has to enter or decide, grouped by who enters it and where.
Values marked **measure it** cannot be invented: they depend on the plant, soil, sensor placement, pump flow and
environment, and must come from real tests.

## A. Entered by the user in the app (API → future frontend)

### A1. Plant profile (`PUT /api/plant/profile`, one new version per save)

| Field | Required | Type / unit | Allowed | What it controls | How to choose it |
|---|---|---|---|---|---|
| `name` | yes | text | 1–80 characters | label of the profile | free text |
| `plant_type`, `growth_stage`, `soil_type`, `growing_context`, `notes` | no | text | ≤ 500 characters | documentation only | free text |
| `moisture_start_pct` | yes | number, % | greater than 0, less than 100 | at or below it: watering is needed (MANUAL alert / AUTO allowed) | **measure it** for this plant and soil |
| `moisture_stop_pct` | yes | number, % | greater than `moisture_start_pct`, at most 100 | at or above it: stop watering (alert / AUTO stop; AUTO never starts above it) | **measure it** |
| `sensor_freshness_s` | yes | whole seconds | 5 – 86400 | a reading older than this is "stale": pump ON is refused and a running pump is stopped | a few times your publish interval (the firmware sends every 5 s by default) |
| `max_runtime_s` | yes | whole seconds | 1 – 86400 | hard limit of continuous pumping; reaching it stops the pump (cannot be switched off by any setting) | **measure it** (pump flow × the water the plant should get) |
| `min_off_s` | yes | whole seconds | 1 – 86400 | cooldown after OFF before the pump may start again | **measure it** (time for water to reach the sensor) |
| `manual_assist_start_grace_s` | yes | whole seconds | 1 – 86400 | MANUAL: time the user has to answer a "start watering" alert before Manual Assist may act | your choice |
| `manual_assist_stop_grace_s` | yes | whole seconds | 1 – 86400 | same for the "stop watering" alert | your choice (usually shorter) |
| `daily_cap_s` | no | whole seconds | 1 – 86400 and at least `max_runtime_s` | maximum total pumping in any rolling 24 h | **measure it** |
| `source` | no | `default` / `user` / `ai_suggested` | | where the values came from (default `user`) | |
| `profile_id` | no | text | | which profile to version (default `default`; one profile today) | |

Rejected with HTTP 422 and a list of `{field, message}` if anything is invalid. **Until a valid profile exists, pump
ON and AUTO are refused.** Saving never edits the old version: a new version is created and becomes active.

### A2. Settings

| Setting | Endpoint | Values | Default | Notes |
|---|---|---|---|---|
| Mode | `PATCH /api/settings/mode` `{mode, reason?}` | `AUTO` / `MANUAL` | `AUTO` on first run, then the last choice | AUTO is refused (409 with a list of blockers) until a profile exists, telemetry is fresh and no emergency stop is active (the AI is not a requirement) |
| Manual Assist | `PATCH /api/settings` `{manual_assist_enabled}` | true / false | false | only acts in MANUAL, after the alert's grace period; safety stops stay active either way |
| AI | `PATCH /api/settings` `{ai_enabled}` | true / false | true | master switch. Off: no predictions, no forecast, no early warning. AUTO, MANUAL, safety and the actual start/stop notices are unaffected. See `AI_SETTINGS_AND_NOTIFICATIONS.md` |
| AI early warning | `PATCH /api/settings` `{ai_early_warning_enabled}` | true / false | true | **depends on the AI switch**: while the AI is off it cannot be changed (HTTP 409 `setting_disabled_by_dependency`) and the UI shows it disabled; its value is remembered and restored when the AI is turned on |

The settings `ai_confidence_threshold`, `ai_forecast_horizon_minutes` and `PUT /api/ai/context` were **removed** by plan change 001 (AUTO is rule-based, the forecast has fixed 15/30/60-minute horizons and the new models need no operator input). Old values left in the database are ignored.

### A3. Actions the user takes

| Action | Endpoint | Input |
|---|---|---|
| Turn the pump ON/OFF | `POST /api/pump/commands` | `desired_state` (true/false), `device_id`, optional `reason` (≤ 200), optional `idempotency_key` (repeat-safe). ON is refused in AUTO mode |
| Emergency stop / clear | `POST /api/pump/emergency-stop` (`reason?`), `.../clear` | none |
| Answer an alert | `POST /api/alerts/{id}/action` | `action`: `pump_on` / `pump_off` (must match the alert) |
| Acknowledge an alert ("I'm handling it") | `POST /api/alerts/{id}/acknowledge` | none; Manual Assist will then not act on it |
| Accept/reject an AI suggestion | `POST /api/ai/recommendations/{id}/respond` | `response`: `accept` / `reject` |
| Choose the device | `device_id` in pump/status calls | **always send it** when more than one device (for example the simulator and the real station) is running |

## B. Entered once by whoever deploys the system

### B1. Backend `.env` (copy `.env.example`; never commit `.env`)

| Variable | Default | Meaning |
|---|---|---|
| `MQTT_BROKER`, `MQTT_PORT` | `localhost`, `1883` | broker address (a public broker is for throw-away tests only) |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | empty | broker login |
| `MQTT_TELEMETRY_TOPIC`, `MQTT_PUMP_TOPIC`, `MQTT_PUMP_ACK_TOPIC` | `smart-irrigation/telemetry`, `.../actuators/pump`, `.../actuators/pump/ack` | must equal the firmware's topics |
| `API_AUTH_TOKEN` | empty (open) | **set it** before exposing the API |
| `CORS_ALLOWED_ORIGINS` | `*` | list the frontend URL(s) in production |
| `AEROSOIL_RUNTIME` | `full` | `full` (ingestion + control), `api`, `disabled` |
| `APP_DATABASE_PATH`, `TELEMETRY_DATABASE_DIR` | under `storage/` | where data is kept |
| `PUMP_COMMAND_TTL_S`, `PUMP_ACK_TIMEOUT_S`, `PUMP_CONFIRMATION_RULE`, `PUMP_MISMATCH_GRACE_S` | 30, 10, `either`, 15 | command lifetime, ack wait, how a command counts as confirmed |
| `ALLOW_SIMULATOR_SOURCE` | `true` | set `false` in production |
| `CONTROL_TICK_S`, `AI_STRICT_SKLEARN_VERSION` | 2, 1 | watchdog period; refuse a mismatched scikit-learn |

### B2. Firmware (`01_hardware/firmware`)

`include/secrets.h` (copy from `secrets.example.h`, never commit): `WIFI_SSID`, `WIFI_PASSWORD`, `MQTT_HOST`,
`MQTT_PORT`, `MQTT_USERNAME`, `MQTT_PASSWORD`, `MQTT_CLIENT_ID`.

`include/config.h`:

| Setting | Current value | Status |
|---|---|---|
| `DEVICE_ID` | `esp32_station_01` | **must be unique per device** (the simulator must use a different id) |
| Pins (RS485, I²C, relay) | from the wiring guide | set |
| Register order | moisture, temperature, EC, pH, N, P, K | confirmed |
| `SENSOR_REG_START` | `0x0000` | **assumed**, verify on the first read |
| `MODBUS_BAUD` | 4800 | **confirm** (4800 or 9600) |
| `MODBUS_SLAVE_ID` | 1 | **confirm** (default 1) |
| `RELAY_ACTIVE_LEVEL` | 0 (active-LOW) | confirmed |
| Display | U8g2, `SSD1306_128X32_UNIVISION`, 0x3C | confirmed |
| `SENSOR_HAS_EC`, `SENSOR_HAS_NPK` | 1, 1 | set 0 if the sensor variant lacks them (sent as `null`) |
| `SENSOR_INTERVAL_MS` | 5000 | your choice |
| `ENABLE_PHYSICAL_PUMP` | 0 (simulated) | change only after supervised hardware validation |
| `PUMP_DEVICE_MAX_ON_MS` | 300000 | **placeholder**: set after validation |
| `NTP_SERVER_1/2` | `pool.ntp.org`, `time.google.com` | change if your network blocks them |

### B3. Simulator (`python -m simulators.mock_esp32`)

`--scenario` (see `--list`), `--interval` (s), `--speedup`, `--seed`, `--device-id` (use a **different id from the real
station**), `--cycles`, `--api-base` (lets the "user" scenarios answer alerts).

### B4. Development only

`python -m tools.seed_dev_environment [--mode MANUAL]` saves **placeholder** profile values and model context so the
simulator can run end to end. Never use it for a real plant.
