# AeroSoil Software

<p align="center"><img src="frontend/assets/AEROSOIL_Droplet_Impact_loop.gif" alt="AeroSoil loop logo" width="560"></p>

## 1. Overview

`02_software/` holds the whole software side of AeroSoil: the **backend** (MQTT ingestion, storage, REST API, pump control, AI integration) and the **frontend** (web dashboard).

The backend receives soil telemetry from the ESP32 station (or a simulator) over MQTT, validates it against telemetry schema v2, stores it, decides when the pump must run, and is the only component that publishes pump commands. It exposes everything through a FastAPI REST API.

The backend provides:

- MQTT broker connectivity testing and a subscriber that receives and processes telemetry.
- Strict Pydantic telemetry models and a JSON Schema (`schemas/telemetry.schema.json`, schema v2 with EC and `schema_version`).
- Validation, supported legacy field normalization (pre-v2 messages are repaired and upgraded).
- Raw telemetry database, primary telemetry database and repository, database initialization, management and rotation.
- Invalid telemetry processing, failed telemetry recovery, duplicate detection and conflict handling, JSONL audit records.
- Per-message data lineage and an append-only unified event log.
- **Pump control plane:** `PumpController` (single authority), command lifecycle with a Response Block (`PENDING / CONFIRMED / REJECTED / TIMEOUT / FAILED`), ACK idempotency and re-delivery, mandatory safety rules, emergency stop.
- **Modes:** AUTO (rule-based), MANUAL (alerts) and Manual Assist; plant profile; settings; alerts.
- **AI integration** with the new AI package in `../03_ai` (time to the start threshold and no-irrigation moisture forecast, recommendations). The AI never commands the pump.
- A FastAPI application: `/api/health`, `/api/telemetry`, `/api/pump`, `/api/settings`, `/api/plant`, `/api/alerts`, `/api/ai`, `/api/logs`, with an optional shared token.
- ESP32 station simulator (16 scenarios), invalid-telemetry simulator, MQTT scenario simulator, AI dataset simulator.
- Automated tests for every layer, MQTT utility scripts and a testing guide.

The frontend (`frontend/`) is a build-free web app with nine pages (landing, login, onboarding, dashboard, structure, health, log, settings, about) that talks to the real REST API. See `frontend/README.md`.

A successful software test does not by itself establish that a physical sensor or pump operates correctly; the pump runs in simulation mode unless the firmware is built with `ENABLE_PHYSICAL_PUMP 1`.

---

## 2. Project Structure

Source layout (generated caches and runtime storage files are omitted; `backend/backend_tree.txt` holds a plain listing).

```text
02_software/
├── README.md
├── backend/
│   ├── .env.example   requirements.txt   pytest.ini   config.py   subscriber.py
│   ├── IMPLEMENTATION_STATUS.md   TESTING_GUIDE.md   backend_tree.txt
│   ├── api/
│   │   ├── main.py   deps.py   schemas.py
│   │   └── routes/   health, telemetry, pump, settings (+ plant), alerts, ai, logs
│   ├── database/     connection.py, database_manager.py, raw_database_manager.py, app_database.py
│   ├── models/       telemetry.py
│   ├── repositories/ telemetry_repository.py
│   ├── schemas/      telemetry.schema.json (v2), telemetry.v1.schema.json
│   ├── services/     validation, invalid_telemetry_processor, telemetry_recovery_service, reprocessed_log,
│   │                 pump_controller, mqtt_actuator, mqtt_bus, command_view, decision_engine, mode_manager,
│   │                 alert_service, settings_service, ai_service, ai_recommendations, device_state, heartbeat,
│   │                 event_log, event_types, lineage, health_components, maintenance, runtime
│   ├── simulators/   mock_esp32, mock_esp32_invalid_telemetry, mqtt_scenario_simulator,
│   │                 esp32_station, scenarios, station_runner
│   ├── ai_dataset_simulator/   simulator that generates the AI training datasets (see its README)
│   ├── tools/        maintenance.py, seed_dev_environment.py
│   ├── storage/      databases/, raw_databases/, app/, failed/, invalid/, reprocessed/
│   ├── docs/         CONTROL_PLANE.md, SETTINGS_REFERENCE.md, AI_SETTINGS_AND_NOTIFICATIONS.md, ai_plan/
│   └── tests/        automated pytest suite, MQTT utility scripts, temporary/ checks
│
└── frontend/
    ├── index.html   package.json   README.md
    ├── css/          tokens.css, base.css, app.css, stage.css
    ├── js/           main, router, shell, store, api, config, ui, charts, settingsform, three-scenes
    │   └── pages/    landing, login, onboarding, dashboard, structure, health, log, settings, about
    ├── assets/       AeroSoil_Logo.png, AeroSoil_Logo_transparent.png, loop video/GIF, wiring_diagram.png
    ├── scripts/      serve.mjs, vendor-three.mjs
    ├── vendor/       three.module.js (placed by `npm run vendor`)
    └── tests/        e2e.mjs (Playwright), mock-backend.mjs (test fixture), screens/
```

### 2.1 Directory Responsibilities

| Directory or file | Responsibility |
|---|---|
| `backend/api/` | REST API application, dependencies (token auth) and routes. |
| `backend/database/` | Telemetry, raw telemetry and application database management. |
| `backend/models/` | Structured telemetry models and validation constraints. |
| `backend/repositories/` | Telemetry persistence and retrieval. |
| `backend/schemas/` | JSON Schema of telemetry messages (v2 is the source of truth). |
| `backend/services/` | Validation, recovery, pump control, decision engine, alerts, settings, AI service, event log, lineage, runtime. |
| `backend/simulators/` | ESP32 station simulator, invalid-telemetry simulator, scenario simulator. |
| `backend/ai_dataset_simulator/` | Generates the datasets used to train the models in `../03_ai`. |
| `backend/tools/` | Maintenance commands and the development seed. |
| `backend/storage/` | Runtime databases and JSONL records (created while the application runs). |
| `backend/docs/` | Control plane, settings reference, AI settings and the AI plan documents. |
| `backend/tests/` | Automated tests and manual MQTT scripts. |
| `backend/subscriber.py` | MQTT subscriber entry point. |
| `backend/requirements.txt` | Python dependencies (including the new AI) and the frontend requirements list. |
| `backend/.env.example` | Configuration template. |
| `frontend/` | The web dashboard (see `frontend/README.md`). |

---

## 3. Requirements

- Python 3.12 or newer (the CI runs 3.12; `scikit-learn==1.9.1` needs a recent Python).
- The Python dependencies listed in `backend/requirements.txt`, including the new AI stack (`scikit-learn==1.9.1`, `scipy`, `numpy`, `pandas`, `joblib`). The legacy AI (scikit-learn 1.6.1) is not used.
- For the frontend: Node.js 18 or newer, `three@0.160.0` (installed once with `npm run vendor`) and, for the tests only, `playwright` (see `frontend/README.md`).
- Write permission for the backend storage directories.
- Network access for tests that connect to an MQTT broker.
- A configured MQTT broker for live messaging tests.
- A suitable local environment for running the REST API.

Most automated tests can run without a live public MQTT broker when they use mocks or isolated resources. Tests that rely on actual MQTT connections and the simulators require a reachable broker.

---

## 4. Install Dependencies

Open CMD or PowerShell in the `02_software` directory and run:

```powershell
python -m pip install -r backend/requirements.txt
```

Alternatively, from the `02_software/backend` directory:

```powershell
python -m pip install -r requirements.txt
```

Verify Python and pytest:

```powershell
python --version
python -m pytest --version
```

Install dependencies before running the backend application, API, simulators, or automated tests.

Frontend (separate, npm):

```powershell
cd frontend
npm run vendor     # once, needs internet: places Three.js 0.160.0
npm start          # http://127.0.0.1:5173
```

For a more isolated development setup, use a Python virtual environment.

---

## 5. Configuration

The example configuration uses a local broker (`localhost`). A public broker is acceptable only for throw-away tests.

| Setting | Example value |
|---|---|
| Broker host | `localhost` |
| Broker port | `1883` |
| Telemetry topic | `smart-irrigation/telemetry` |
| Pump command topic | `smart-irrigation/actuators/pump` |
| Pump ACK topic | `smart-irrigation/actuators/pump/ack` |
| Standard mock publishing interval | 5 seconds, subject to implementation |
| Recovery retry limit | `3` by default |
| Recovery worker interval | `30` seconds when started with the documented default interval |

The configuration template is located at:

`backend/.env.example`

Example MQTT settings:

```dotenv
MQTT_BROKER=localhost
MQTT_PORT=1883
MQTT_USERNAME=
MQTT_PASSWORD=
MQTT_TIMEOUT=10

MQTT_TELEMETRY_TOPIC=smart-irrigation/telemetry
MQTT_PUMP_TOPIC=smart-irrigation/actuators/pump
MQTT_PUMP_ACK_TOPIC=smart-irrigation/actuators/pump/ack

TELEMETRY_DATABASE_DIR=storage/databases
TELEMETRY_DB_MAX_SIZE_MB=500

RAW_TELEMETRY_DB_MAX_SIZE_MB=500

APP_DATABASE_PATH=storage/app/aerosoil_app.db
AEROSOIL_RUNTIME=full
API_AUTH_TOKEN=
CORS_ALLOWED_ORIGINS=*
```

The recovery service also supports these settings:

```dotenv
TELEMETRY_RECOVERY_MAX_RETRIES=3
INVALID_FILE_MAX_MB=500
```

These settings configure the retry limit and the JSONL file-size limit used by the relevant recovery-service helpers.

**Configuration note:** `.env.example` is a template. Python's `os.getenv()` does not automatically load `.env.example`. A script must explicitly load an environment file or receive environment variables through its execution environment.

The effective environment-variable names and storage paths depend on the implementation of each module. Check the corresponding code before assuming that every setting listed here is read by every component.

Never replace a working local configuration without preserving its existing settings. Do not commit real credentials or secrets.

### Public MQTT Broker Warning

The public MQTT broker is suitable for development and testing only.

- Public topics may be accessed by unrelated clients.
- Port `1883` does not provide TLS encryption.
- Test payloads may be observed by other subscribers.
- Public topics should not be used for sensitive telemetry or production actuator control.

Use an appropriately secured broker for deployment.

---

## 6. MQTT Telemetry Ingestion Pipeline

The MQTT telemetry pipeline receives messages from publishers and processes them through the backend.

Relevant components include:

- `backend/subscriber.py`: Receives MQTT messages and coordinates incoming telemetry processing.
- `backend/models/telemetry.py`: Defines the expected telemetry structure and type constraints.
- `backend/services/validation.py`: Provides telemetry parsing and validation functionality.
- `backend/repositories/telemetry_repository.py`: Provides the primary telemetry persistence and retrieval interface.
- `backend/database/connection.py`: Provides database connection functionality.
- `backend/database/database_manager.py`: Manages the primary telemetry database.
- `backend/database/raw_database_manager.py`: Manages raw telemetry database operations.
- `backend/services/invalid_telemetry_processor.py`: Handles invalid records and supported processing or repair operations.
- `backend/services/telemetry_recovery_service.py`: Retries eligible failed records and records processing outcomes.

The exact execution path depends on the subscriber implementation and the result of each processing stage.

### 6.1 Start the Subscriber

From the `02_software/backend` directory:

```powershell
python subscriber.py
```

The subscriber connects to its configured MQTT broker and subscribes to the telemetry topic used by the implementation.

The standard development telemetry topic is:

`smart-irrigation/telemetry`

Start the subscriber before starting a simulator so incoming messages can be observed.

### 6.2 Start the Valid Telemetry Simulator

Open a second terminal in the backend directory:

```powershell
python simulators/mock_esp32.py
```

This simulator represents an ESP32 device publishing normal sensor telemetry.

Check the simulator's generated payloads against the current telemetry model and schema. The precise payload fields, publishing interval, and device identifier depend on the implementation.

### 6.3 Start the Invalid Telemetry Simulator

To test invalid or malformed telemetry:

```powershell
python simulators/mock_esp32_invalid_telemetry.py
```

This simulator is intended to exercise invalid telemetry handling.

Inspect the generated payloads to identify which fields, types, or values are deliberately invalid. Observe subscriber logs and inspect the relevant storage records after processing.

### 6.4 Start the MQTT Scenario Simulator

Run:

```powershell
python simulators/mqtt_scenario_simulator.py
```

The scenario simulator is intended to exercise different telemetry conditions.

| Scenario category | Purpose |
|---|---|
| `valid` | Tests telemetry intended to pass validation. |
| `repairable` | Tests payloads that may be repaired by supported normalization rules. |
| `irreparable` | Tests payloads that should remain invalid when repair is unsuccessful. |
| `duplicate` | Exercises duplicate telemetry handling. |
| `malformed` | Exercises malformed JSON handling. |
| `burst` | Exercises repeated or high-volume message ingestion. |

These names describe intended scenarios. Confirm the actual supported scenario names and command-line arguments in `mqtt_scenario_simulator.py` before running a specific scenario.

The observed outcome depends on the payload, subscriber behavior, database state, and broker delivery.

### 6.5 Verify the Ingestion Pipeline

For an end-to-end telemetry test, verify that:

1. The publisher reports its publishing activity.
2. The subscriber receives messages on the expected topic.
3. Valid payloads pass model validation.
4. Accepted telemetry is persisted through the repository and database layer.
5. Invalid payloads follow the configured invalid-message processing path.
6. Failed records are retained when they require additional attempts.
7. Reprocessing outcomes are recorded in the appropriate audit files.
8. Duplicate messages are handled according to the repository's duplicate-detection rules.

Stop each running script with `Ctrl+C`.

**Important:** Successful MQTT publication proves that a publisher attempted to send a message. It does not, by itself, prove that the subscriber received it, validation succeeded, or a database transaction completed.

---

## 7. MQTT Topics and Telemetry Schema

All publishers and subscribers must use compatible topic names, field names, data types, and units.

### 7.1 MQTT Topics

| Type | MQTT topic | Purpose |
|---|---|---|
| Telemetry | `smart-irrigation/telemetry` | Carries sensor readings and reported actuator state (ESP32 → backend). |
| Pump commands | `smart-irrigation/actuators/pump` | Carries pump ON/OFF commands (backend `PumpController` → ESP32). |
| Pump acknowledgements | `smart-irrigation/actuators/pump/ack` | Carries the device's answer to each command (ESP32 → backend). |

Telemetry, commands and acknowledgements use separate topics and are handled according to their respective payload contracts.

### 7.2 Telemetry JSON Payload

The reference schema is defined in:

`backend/schemas/telemetry.schema.json`

The Pydantic model is defined in:

`backend/models/telemetry.py`

Example payload:

```json
{
  "device_id": "esp32_station_01",
  "timestamp": 1729000000,
  "sensors": {
    "soil_moisture_pct": 45.2,
    "soil_temperature_c": 22.4,
    "soil_ph": 6.8,
    "nitrogen_mg_kg": null,
    "phosphorus_mg_kg": null,
    "potassium_mg_kg": null
  },
  "actuators": {
    "pump_state": false
  }
}
```

This is an illustrative payload. The current model and JSON Schema are the authoritative definitions for the implementation.

### 7.3 Fields, Data Types, and Units

| Field | Data type | Unit or description |
|---|---|---|
| `device_id` | String | Sending device identifier. |
| `timestamp` | Integer | Unix timestamp in seconds. |
| `sensors` | Object | Soil sensor readings. |
| `actuators` | Object | Actuator state information. |
| `soil_moisture_pct` | Number | Soil moisture percentage. |
| `soil_temperature_c` | Number | Soil temperature in degrees Celsius. |
| `soil_ph` | Number | Soil pH. |
| `nitrogen_mg_kg` | Number or `null` | Nitrogen concentration in mg/kg. |
| `phosphorus_mg_kg` | Number or `null` | Phosphorus concentration in mg/kg. |
| `potassium_mg_kg` | Number or `null` | Potassium concentration in mg/kg. |
| `pump_state` | Boolean | `true` means ON; `false` means OFF. |

The model defines the required fields, accepted types, ranges, and constraints. Consult the actual model and schema when changing the telemetry contract.

### 7.4 Telemetry Validation Rules

The telemetry model uses Pydantic with strict validation.

The documented validation requirements include:

- `device_id` must be a non-empty string.
- `timestamp` must be a positive integer representing Unix seconds rather than milliseconds.
- `sensors` and `actuators` must have the required structure.
- `soil_moisture_pct` must be between `0` and `100`, inclusive.
- `soil_temperature_c` must be a finite numeric value.
- `soil_ph` must be between `0` and `14`, inclusive.
- NPK readings must be non-negative finite numbers or JSON `null`.
- `pump_state` must be a strict Boolean.
- Required fields cannot be omitted.
- Unexpected fields are rejected when forbidden by the model.
- Numeric strings and Boolean values must not be silently accepted as sensor numbers.

The exact accepted types and constraints are defined by `models/telemetry.py`. Keep the Pydantic model and JSON Schema consistent when changing telemetry fields.

### 7.5 NPK Fields Policy

The following fields belong inside the `sensors` object:

- `nitrogen_mg_kg`
- `phosphorus_mg_kg`
- `potassium_mg_kg`

When readings are unavailable, use JSON `null` if permitted by the schema.

Do not use the string `"null"` or substitute zero merely because a measurement is unavailable.

A `null` value means that a reading is unavailable; it does not mean the measured concentration is zero.

### 7.6 Pump Command and Acknowledgement Payloads

Commands are published only by the backend `PumpController` (through `MqttActuator`). They are flat JSON objects:

```json
{"schema":1,"command_id":"cmd-0001","device_id":"esp32_station_01","pump_state":true,
 "issued_at":1790000000,"expires_at":1790000030,"source":"AUTO","sent_at_ms":1790000000123}
```

The device answers on `smart-irrigation/actuators/pump/ack`:

```json
{"command_id":"cmd-0001","device_id":"esp32_station_01","result":"accepted","reason":null,
 "reported_state":true,"timestamp":1790000005,"operating_mode":"SIMULATION","processing_ms":0}
```

Rules:

- `pump_state` must be a JSON Boolean; `true` means ON, `false` means OFF.
- OFF is always applied by the device. ON is applied only with a synchronised device clock and an unexpired command (`time_not_synced` / `expired` otherwise).
- `result` is `accepted` or `rejected` (`reason` explains a rejection). `reported_state` is the state the device actually reports; `operating_mode` is `SIMULATION` or `PHYSICAL`.
- A successful MQTT publish only means "accepted for publication". The backend marks a command `CONFIRMED` when the ACK (or a later telemetry reading) reports the desired state; otherwise it ends `TIMEOUT` or `REJECTED`.
- The same `command_id` is answered with the same ACK and executed once; an unacknowledged command is re-published (same id and expiry) after `PUMP_REDELIVER_AFTER_S`.

The manual scripts `tests/pump_command_test.py` and `tests/pump_command_publisher.py` exercise plain MQTT delivery. Full details: `backend/docs/CONTROL_PLANE.md`.

---

## 8. Data Storage and Database Architecture

The backend uses separate storage locations for primary telemetry databases, raw telemetry, failed messages, invalid records, and reprocessing audit logs.

The storage directory is:

`backend/storage/`

### 8.1 Primary Telemetry Database

Location:

`backend/storage/databases/`

Relevant modules:

- `backend/database/connection.py`
- `backend/database/database_manager.py`
- `backend/repositories/telemetry_repository.py`

The database connection and manager modules provide database infrastructure. The repository provides application-level telemetry persistence and retrieval operations.

Repository behavior includes saving and retrieving telemetry and handling duplicates or conflicts according to its implementation.

The database schema and SQL operations are defined in the corresponding Python modules.

### 8.2 Raw Telemetry Database

Location:

`backend/storage/raw_databases/`

Relevant module:

`backend/database/raw_database_manager.py`

The raw database is a separate storage component intended to retain incoming telemetry independently of the primary validated telemetry database.

Raw records can support troubleshooting and investigation when a payload is rejected or requires repair.

The exact conditions under which a message is written to raw storage depend on the subscriber and database manager implementation. Do not assume that every received message is persisted there unless that behavior is confirmed in the active processing path.

### 8.3 Database Management and Rotation

Database management is implemented in `database/database_manager.py` and raw database operations are implemented in `database/raw_database_manager.py`.

Configuration includes:

- `TELEMETRY_DATABASE_DIR`: Primary telemetry database directory.
- `TELEMETRY_DB_MAX_SIZE_MB`: Configured primary database size limit.
- `RAW_TELEMETRY_DB_MAX_SIZE_MB`: Configured raw database size limit.

These settings describe the configuration contract. Confirm how each manager enforces its limits before relying on a specific rotation policy.

### 8.4 Telemetry Repository

The repository is implemented in:

`backend/repositories/telemetry_repository.py`

The repository separates telemetry persistence from MQTT message handling.

Its responsibilities include:

- Saving validated telemetry.
- Detecting duplicate readings.
- Detecting conflicting records.
- Retrieving telemetry records.
- Applying supported query limits.

A duplicate and a conflict are different outcomes. A duplicate is a record already present according to the repository's identity rules. A conflict occurs when an incoming record collides with an existing identity but does not match the expected record.

The exact identity and conflict rules are defined by the repository implementation.

### 8.5 Storage Verification

The current development structure contains:

- A primary telemetry database file.
- A raw telemetry database file.
- Invalid telemetry JSONL files.
- A reprocessed telemetry JSONL file.
- A failed-data directory.

The presence of a database file does not prove that the most recent telemetry was saved correctly. Verify records through the repository, database queries, or API endpoints as appropriate.

Do not manually delete or modify database and recovery files while a subscriber or test process is using them.

---

## 9. Invalid Telemetry Processing

Invalid telemetry processing is implemented in:

`backend/services/invalid_telemetry_processor.py`

The service handles telemetry that cannot be accepted directly by the standard validation path.

Depending on the payload and supported repair rules, processing may include:

- Identifying recognized legacy field aliases.
- Attempting supported normalization or repair.
- Validating the resulting payload.
- Saving repaired telemetry through the repository when it becomes valid.
- Recording invalid processing outcomes.
- Preserving source information for investigation.
- Recording audit information about processing results.

Not every invalid payload can be repaired. Payloads that cannot be safely normalized should remain invalid rather than being converted into apparently valid sensor readings.

### 9.1 Invalid Record Storage

Location:

`backend/storage/invalid/`

Invalid records are stored as JSON Lines (`.jsonl`) audit files.

Each line contains a JSON object representing a recorded event. Record fields may differ between the invalid processor and recovery service because they serve different processing paths.

The recovery service's invalid-record format includes fields such as:

- `received_at`: Time the invalid record was recorded.
- `topic`: Source or processing topic.
- `reason`: Explanation of the invalid result.
- `raw_payload`: Preserved payload representation.

These fields are defined by the recovery service's implementation. The invalid processor may use a different record format.

### 9.2 File Size Limits

The recovery service uses `INVALID_FILE_MAX_MB`, with a documented default of `500`, to limit the size of individual JSONL files handled by its append helper.

When the configured limit is reached, subsequent records may be written to another numbered file.

This setting applies to the relevant JSONL helper; it should not be interpreted as a global size limit for every database or storage component.

### 9.3 Invalid Telemetry Tests

Relevant automated tests include:

- `tests/test_invalid_telemetry_processor.py`
- `tests/test_integration_telemetry_pipeline.py`
- `tests/test_subscriber.py`
- `tests/test_telemetry_recovery.py`

These tests cover invalid processing and related integration paths. The exact assertions and supported repair cases are defined in the test code.

---

## 10. Failed Telemetry Recovery

Failed-message recovery is implemented in:

`backend/services/telemetry_recovery_service.py`

The service retries eligible telemetry records previously stored in the failed-message queue.

Failed records are stored under:

`backend/storage/failed/`

Recovery and reprocessing audit records are stored under:

`backend/storage/reprocessed/`

### 10.1 Failed Message Records

The recovery service stores failed telemetry as JSONL entries containing fields such as:

- `recorded_at`: Time the record was stored.
- `raw_payload`: Original payload representation.
- `reason`: Why the message entered the failed queue.
- `attempts`: Number of attempts already recorded.

The exact record may contain additional fields when a later recovery attempt fails.

Failed records are separate from invalid-record audit records because a transient processing failure and an invalid payload represent different conditions.

### 10.2 Recovery Process

The recovery service's workflow includes:

1. Finding failed JSONL files matching the expected naming pattern.
2. Reading and parsing records.
3. Preserving malformed JSONL lines rather than treating them as valid telemetry.
4. Checking whether a record has exceeded the configured retry limit.
5. Decoding the stored payload.
6. Validating telemetry using the Pydantic model.
7. Attempting to save valid telemetry through the repository.
8. Recording recovery, duplicate, conflict, invalid, or continued-failure outcomes.
9. Retaining records that still require attention.
10. Removing processed failed files only when the processing outcomes have been handled and no records remain that require retention.

The recovery implementation uses an atomic replacement strategy when rewriting failed files. If a replacement cannot be completed, the service should report the problem rather than intentionally discarding remaining records.

Malformed source lines are preserved in the failed file while the service records an audit outcome for them. They are not silently converted into valid telemetry.

### 10.3 Retry Limit

The recovery service supports:

```dotenv
TELEMETRY_RECOVERY_MAX_RETRIES=3
```

The documented default is three attempts.

Records that have reached the configured retry limit remain available for further investigation rather than being retried indefinitely.

Increasing the retry count does not automatically fix the underlying cause of a failed record.

### 10.4 Recovery Audit Records

Recovery outcomes are written to:

`backend/storage/reprocessed/`

Recorded statuses include:

| Status | Meaning |
|---|---|
| `recovered` | Telemetry was successfully saved during recovery. |
| `duplicate` | The repository identified the telemetry as a duplicate. |
| `conflict` | The repository detected a telemetry conflict. |
| `invalid` | The payload failed recovery validation. |
| `failed` | A recovery operation failed and requires another attempt or investigation. |
| `invalid_jsonl_record` | A failed-queue line could not be interpreted as the expected JSON object format. |

The audit format includes processing information such as a timestamp, status, raw payload, reason where applicable, and attempt count. The exact fields depend on the outcome and implementation.

### 10.5 Recovery Worker

The service provides `recovery_worker()`, which repeatedly invokes recovery until its stop event is set.

The documented default worker interval is 30 seconds.

The existence of the worker function does not alone prove that periodic recovery is active in every execution mode. Confirm the subscriber's startup and shutdown logic to verify whether the worker is started automatically.

### 10.6 Recovery Tests

The main recovery test module is:

`tests/test_telemetry_recovery.py`

It covers recovery-related behavior, including the scenarios represented by its test assertions.

Related integration behavior is also tested in:

`tests/test_integration_telemetry_pipeline.py`

A complete recovery verification should establish that eligible records are actually recovered and persisted, and that audit records reflect the outcome. Merely observing the worker start is not sufficient.

---

## 11. REST API

The FastAPI application is `backend/api/main.py`; routes live in `backend/api/routes/`.

| Prefix | Module | Content |
|---|---|---|
| `/api/health` | `health_routes.py` | Overall status, `services` (database, MQTT broker, devices) and `components` (event log, AI, runtime). Open (no token). |
| `/api/telemetry` | `telemetry_routes.py` | `latest` and `history` (device and time filters, `limit`, `offset`, `next_offset`). Open (no token). |
| `/api/pump` | `pump_routes.py` | `POST /commands`, `GET /status`, `GET /commands[/{id}]` (each with the Response Block), `POST /emergency-stop[/clear]`. |
| `/api/settings`, `/api/plant` | `settings_routes.py` | Mode, Manual Assist, the two AI switches, plant profile and its history. |
| `/api/alerts` | `alerts_routes.py` | Alerts, `acknowledge`, `action`. |
| `/api/ai` | `ai_routes.py` | `status`, `forecast`, `recommendation[s]`, `recommendations/{id}/respond`. |
| `/api/logs` | `logs_routes.py` | Unified event log (filters, cursor), `reprocessed`, `lineage`, `lineage/summary`. |

Control, settings, alerts, AI and log endpoints require `Authorization: Bearer <token>` or `X-API-Key` when `API_AUTH_TOKEN` is set. The full table with payloads is in `backend/docs/CONTROL_PLANE.md`.

### 11.1 Start the API

From the backend directory:

```powershell
python -m uvicorn api.main:app --reload --env-file .env
```

`AEROSOIL_RUNTIME=full` (default) also starts ingestion and pump control in the same process. If `uvicorn` is unavailable, install `requirements.txt`.

### 11.2 Swagger UI

`http://127.0.0.1:8000/docs` lists every route, query parameter and response schema, and lets you issue requests.

### 11.3 Health Endpoint

`GET /api/health/` returns the overall status with `services` and `components`.

### 11.4 Telemetry Endpoints

* `GET /api/telemetry/latest`: the latest accepted reading (optionally per `device_id`).
* `GET /api/telemetry/history`: filtered by `device_id`, `start_time`, `end_time`; paged with `limit` and `offset`. Example:

```text
GET /api/telemetry/history?limit=10&device_id=esp32_station_01&start_time=2026-10-24T01:00:00Z&end_time=2026-10-24T01:10:00Z
```

### 11.5 API Automated Tests

```powershell
python -m pytest tests/test_api.py tests/test_api_control.py tests/test_history_pagination.py -v
```

---

## 12. Automated Testing

The permanent automated test suite is located in:

`backend/tests/`

The project uses pytest for automated tests.

### 12.1 Run the Complete Test Suite

From the backend directory:

```powershell
python -m pytest tests -v
```

For shorter output:

```powershell
python -m pytest tests -q
```

For detailed failure output:

```powershell
python -m pytest tests -vv --tb=long
```

To stop at the first failure:

```powershell
python -m pytest tests -x -v
```

To list discovered tests without executing them:

```powershell
python -m pytest tests --collect-only -q
```

### 12.2 Automated Test Coverage

| Test file | Purpose |
|---|---|
| `test_api.py` | Tests API routes and response behavior covered by the test assertions. |
| `test_database_manager.py` | Tests primary database initialization and management operations. |
| `test_raw_database_manager.py` | Tests raw telemetry database operations. |
| `test_telemetry_repository.py` | Tests telemetry persistence, retrieval, duplicate detection, and conflict handling covered by the suite. |
| `test_validation.py` | Tests telemetry parsing and validation constraints. |
| `test_subscriber.py` | Tests subscriber message handling and related processing behavior. |
| `test_invalid_telemetry_processor.py` | Tests invalid telemetry processing and supported repair or audit behavior. |
| `test_telemetry_recovery.py` | Tests failed telemetry recovery and its supported outcomes. |
| `test_integration_telemetry_pipeline.py` | Tests interactions between multiple telemetry pipeline components. |
| `test_schema_v2.py`, `test_firmware_contract.py`, `test_hardware_docs.py` | Schema v2 consistency (Pydantic vs JSON schema, simulator scenarios, AI contract), firmware sample messages, pin map vs `config.h`. |
| `test_ingestion_pipeline.py`, `test_event_log_and_lineage.py`, `test_history_pagination.py`, `test_maintenance.py` | Lineage states, unified event log, history paging, maintenance tools. |
| `test_pump_controller.py`, `test_pump_response_block.py` | Pump controller admission and safety rules, Response Block statuses, ACK idempotency and re-delivery, latency fields. |
| `test_decision_engine.py`, `test_api_control.py`, `test_end_to_end.py` | AUTO / MANUAL / Manual Assist, control API, simulator-to-pump end-to-end runs. |
| `test_ai.py`, `test_ai_closed_loop.py`, `test_ai_settings.py` | AI service with the new models, closed-loop behaviour, the two AI switches. |
| `test_ai_dataset_simulator.py`, `test_plan_stage02..05_*.py` | AI dataset simulator, plant profile contract, telemetry audit and dataset preparation. |
| `test_simulator.py` | The 16 station simulator scenarios. |
| `pump_command_test.py` | Tests the pump-command MQTT workflow; inspect the code to determine which portions are pytest assertions and which require a live broker. |

The exact assertions and coverage are defined by each test file. Do not infer that a specific error case is tested solely from the filename.

### 12.3 Run Individual Test Modules

```powershell
python -m pytest tests/test_api.py -v
```

```powershell
python -m pytest tests/test_database_manager.py -v
```

```powershell
python -m pytest tests/test_raw_database_manager.py -v
```

```powershell
python -m pytest tests/test_telemetry_repository.py -v
```

```powershell
python -m pytest tests/test_validation.py -v
```

```powershell
python -m pytest tests/test_subscriber.py -v
```

```powershell
python -m pytest tests/test_invalid_telemetry_processor.py -v
```

```powershell
python -m pytest tests/test_telemetry_recovery.py -v
```

```powershell
python -m pytest tests/test_integration_telemetry_pipeline.py -v
```

### 12.4 Manual MQTT Utilities

The following files are also present under `tests/`:

- `brokerTEST.py`: MQTT broker connectivity utility.
- `pump_command_publisher.py`: Pump-command publishing utility.
- `pump_command_test.py`: Pump-command testing script.

These scripts are not all automatically discovered as pytest tests merely because they are stored under `tests/`.

Inspect their code before running them, particularly if they publish messages to an external broker or could send commands to physical equipment.

### 12.5 Temporary Development Checks

The following scripts are located under `tests/temporary/`:

- `check_model.py`: Temporary telemetry model check.
- `check_validation.py`: Temporary validation check.

They can be run individually from the backend directory:

```powershell
python tests/temporary/check_model.py
```

```powershell
python tests/temporary/check_validation.py
```

These scripts are optional development checks. Their execution is not automatically included in the pytest test count unless pytest discovers actual tests in them.

### 12.6 Running the Suite

The whole suite passes with the real stack (FastAPI, pydantic, paho-mqtt, pytest, scikit-learn 1.9.1):

```powershell
python -m pytest tests -v
```

The CI (`.github/workflows/backend-tests.yml`) runs the same command on every push and on pull requests to `main`. Read the final summary line of the run for the current counts.

---

## 13. MQTT Broker and Pump Command Testing

### 13.1 Broker Connectivity Test

The connectivity utility is:

`backend/tests/brokerTEST.py`

From the `02_software` directory:

```powershell
python backend/tests/brokerTEST.py
```

Alternatively, from the backend directory:

```powershell
python tests/brokerTEST.py
```

The actual output depends on the script implementation.

A successful result verifies broker connectivity at the time of the test. It does not independently verify telemetry validation, database persistence, or pump operation.

### 13.2 Pump Command Delivery Test

The relevant scripts are:

- `backend/tests/pump_command_test.py`
- `backend/tests/pump_command_publisher.py`

From the backend directory, start the command test:

```powershell
python tests/pump_command_test.py
```

Open a second terminal and run the publisher:

```powershell
python tests/pump_command_publisher.py
```

Follow any prompts shown by the publisher.

Verify that both scripts use the same broker and command topic.

**Important:** This procedure tests MQTT message delivery. It does not establish that a physical ESP32 executed the command or that a pump changed state.

Before running command publishers against real equipment, confirm the broker address, topic, payload, and possible hardware effects.

---

## 14. Current Implementation Status

| Component | Purpose | Status |
|---|---|---|
| MQTT configuration | Broker and topic settings | Implemented (`config.py`, `.env.example`). |
| `simulators/` | ESP32 station simulator (16 scenarios), invalid-telemetry simulator, scenario simulator | Implemented and tested (`test_simulator.py`, `test_end_to_end.py`). |
| `subscriber.py` | Receives and processes telemetry | Implemented and tested. |
| `models/telemetry.py`, `schemas/telemetry.schema.json` | Telemetry contract (schema v2) | Implemented; kept consistent by `test_schema_v2.py`. |
| `services/validation.py` | Parses and validates telemetry | Implemented and tested. |
| `database/` and `repositories/` | Primary, raw and application databases, repository | Implemented and tested. |
| `services/invalid_telemetry_processor.py`, `telemetry_recovery_service.py` | Invalid handling, repair, failed-message recovery | Implemented and tested. |
| `services/event_log.py`, `lineage.py` | Unified event log and per-message lineage | Implemented and tested. |
| `services/pump_controller.py` and `mqtt_actuator.py` | Single pump authority, lifecycle, Response Block, safety | Implemented and tested. |
| `services/decision_engine.py`, `alert_service.py`, `mode_manager.py` | AUTO / MANUAL / Manual Assist, alerts | Implemented and tested. |
| `services/ai_service.py`, `ai_recommendations.py` | New AI integration (`../03_ai`) | Implemented and tested. |
| `api/` | FastAPI application and routes | Implemented and tested (`test_api.py`, `test_api_control.py`). |
| `frontend/` | Web dashboard, nine pages | Implemented; end-to-end tests in `frontend/tests/e2e.mjs`. |
| Pump command MQTT scripts | Command publishing and receiving utilities | Available under `backend/tests/`. |
| ESP32 firmware | Station firmware | `../01_hardware/firmware`; pump in simulation mode by default. |

Details per work package: `backend/IMPLEMENTATION_STATUS.md`.

---

## 15. Security Notes

- Never commit real `.env` files, passwords, or private broker credentials.
- Keep `.env.example` limited to non-secret development defaults and placeholders.
- Public MQTT topics are not private.
- Port `1883` does not provide TLS encryption.
- Do not use a public broker for sensitive data or production pump control.
- Use broker authentication, TLS, access controls, and appropriate topic permissions before deployment outside the test environment.
- Review raw telemetry and audit logs before sharing them because they may contain device identifiers or original payloads.
- Do not delete failed or invalid records before investigating whether they contain messages that require recovery.
- Use an isolated test environment when testing commands that might affect real equipment.

---

## 16. Repository Workflow

- Make changes on the assigned feature branch.
- Do not push directly to `main`.
- Include required dependencies and documentation with each implementation.
- Keep the Pydantic telemetry model and JSON Schema consistent.
- Run the relevant automated tests after changing validation, database, repository, recovery, or API logic.
- Run the complete pytest suite before opening a Pull Request.
- Perform live MQTT tests separately when changing broker connectivity, publishers, subscribers, or pump-command handling.
- Verify the API separately when changing route definitions or response schemas.
- Review failed, invalid, and reprocessed records when testing telemetry recovery.
- Open a Pull Request for review before merging into `main`.

For detailed test instructions, simulator procedures, API verification, and troubleshooting, refer to:

`backend/TESTING_GUIDE.md`

## Control plane (pump control, AUTO/MANUAL, logs)

See `backend/docs/CONTROL_PLANE.md` for the architecture, API summary and the no-hardware run-through, and
`backend/IMPLEMENTATION_STATUS.md` for the status of every work package.

## Frontend

See `frontend/README.md` for running, requirements, tests and the page list; `../docs/FRONTEND_IMPLEMENTATION_REPORT.md` for the implementation report.
