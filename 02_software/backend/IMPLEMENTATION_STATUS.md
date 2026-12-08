# Implementation status

Status of the *AeroSoil Detailed Backend Implementation Plan* against this branch. "Verified" says how.

## Work packages

| WP | Status | Where | Verified by |
|---|---|---|---|
| 1 Full simulator | Done | `simulators/esp32_station.py`, `scenarios.py`, `station_runner.py`, `mock_esp32.py` (all 16 plan scenarios) | `test_simulator.py`, `test_end_to_end.py` |
| 2 APIs | Done | `api/routes/*` (pump, settings, plant, alerts, ai, logs, lineage, health) | `test_api_control.py` (*) |
| 3 Persistent settings/profile | Done | `services/settings_service.py`, `database/app_database.py` | `test_api_control.py`, `test_decision_engine.py` |
| 4 Pump Controller + safety | Done | `services/pump_controller.py`, `mqtt_actuator.py`, `mqtt_bus.py` | `test_pump_controller.py` (35 tests) |
| 5 MANUAL + Manual Assist | Done | `services/decision_engine.py`, `alert_service.py`, `mode_manager.py` | `test_decision_engine.py`, `test_end_to_end.py` |
| 6 AI integration | Done, **blocked on a data decision** (see below) | `03_ai_legacy/src/*`, `services/ai_service.py`, `ai_recommendations.py` | `test_ai.py` |
| 7 AUTO | Done | `services/decision_engine.py` | `test_decision_engine.py`, `test_end_to_end.py` |
| 8 Unified log + lineage | Done | `services/event_log.py`, `lineage.py`, hooks in `subscriber.py`, invalid processor, recovery service | `test_event_log_and_lineage.py`, `test_ingestion_pipeline.py` |
| 9 End-to-end + operations | Done | `tests/test_end_to_end.py`, `services/runtime.py`, `tools/`, docs | see below |
| 10 Hardware in the loop | **Not started** (deferred by plan) | | |

## Schema v2 and hardware firmware (added after the first delivery)

* **One schema:** `schemas/telemetry.schema.json` is now **v2** and the single source of truth (v1 is kept as
  `telemetry.v1.schema.json`). New: `schema_version` (must be 2), `soil_ec_us_cm` (µS/cm, passed through exactly
  as the sensor reports it, `null` = unavailable), temperature −40..80, pH 0..14 (full scale), NPK 0..1999.
  The `timestamp` is documented as the ESP32's NTP-synchronised UTC time (the firmware never publishes before
  the first sync).
* **Backend updated to v2:** Pydantic model, telemetry database (new `soil_ec_us_cm` column added automatically to
  existing databases; old rows read as `null`), repository (duplicate/conflict now consider EC), history API,
  `device_state`, simulator (`ec_unavailable` scenario added), scenario simulator.
* **Pre-v2 devices keep working:** a message without `schema_version` fails strict validation, goes to the repair
  queue and is upgraded (`schema_version = 2`, EC = `null`, never 0), ending as `REPAIR_SAVED_TO_DATASET`.
  A message that declares another version is not touched and ends `INVALID`.
* **Consistency tests** (`tests/test_schema_v2.py`): the Pydantic model and the JSON schema agree on 28 cases;
  every simulator scenario is schema-valid; the AI feature contract only references sensors the schema defines;
  the sample messages produced by the firmware (`01_hardware/firmware/test/fixtures`) are accepted by the backend.
* **AI:** paused by decision (see `03_ai_legacy/README.md`). The control plane still passes EC through to the AI layer but
  the current model contract ignores it.
* **Firmware:** `01_hardware/firmware` (PlatformIO). See its README for wiring, what is simulated, and what is
  unverified (**register map**, never run on a board).
* Hardware facts confirmed by the owner and applied: register **order** (moisture, temperature, EC, pH, N, P, K),
  relay **active-LOW**, display library **U8g2** (`SSD1306_128X32_UNIVISION`). Still unconfirmed: the first register
  address (0x0000 assumed), baud rate and slave id. The firmware publishes nothing if a read fails or is out of range.

* **Circuits folder:** `01_hardware/circuits` now holds `wiring/WIRING.md` (pin map, connection table, safety notes, power,
  BOM, bring-up checklist), a connection diagram (`schematics/wiring_diagram.svg/.png`, generated from `pinmap.json`) and
  a test that keeps it equal to `config.h`. It was written from the wiring guide, `config.h` and the owner's answers;
  nothing in it has been measured on a real circuit. Items tagged `[TBD]` (MAX485 supply, relay and pump specs, ESP32
  power source, divider values) need your real parts. No KiCad/Fritzing project exists.

## What was and was not verified

The development sandbox had **no network** and lacked **pydantic, FastAPI, paho-mqtt and pytest**. To run
the tests there I wrote throw-away stand-ins (outside the repo, never shipped) for those four and ran the
suite with them:

* **375 backend tests passed, 1 skipped** (the shipped-model inference test, which needs scikit-learn 1.6.x).
  This includes the pre-existing non-API tests (fixtures updated to schema v2) and all new domain, simulator,
  subscriber, end-to-end, schema and API-handler tests. The 36 firmware unit tests are separate (see the firmware README).
* **12 pre-existing `tests/test_api.py` tests could not pass in the sandbox.** They fail identically on the
  original, untouched code, because they exercise behaviour of the real FastAPI (query-constraint 422s, CORS
  headers, content types) that my stand-in does not emulate. **Run them with the real stack.**
* **Not exercised at all:** real FastAPI request parsing/validation and serialisation for the new routes
  (the handlers and logic ran; FastAPI's own layer did not), real pydantic v2, real paho-mqtt against a real
  broker, and the shipped `.joblib` inference (it needs scikit-learn 1.6.1; under 1.9.1 it loads but fails).
  AI logic was tested with a model trained in the test environment with the same structure.

First thing to do on your machine:

```bash
cd 02_software/backend
pip install -r requirements.txt pytest httpx
python -m pytest
```

Expect surprises mainly in the new API tests (they were validated against a stand-in, not real FastAPI).

(*) `test_api_control.py` ran against the stand-in as described above.

## Blocker: the AI model needs inputs the hardware contract does not provide

`Soil Humidity` and `Time` are required model inputs without a telemetry source; replacing them with constants
drops held-out accuracy from ~94 % to ~66 %. AUTO is therefore gated on operator-supplied values and flagged
as unverified. Details and numbers: `03_ai_legacy/README.md`. **Decision needed:** extend the telemetry contract
(firmware) or retrain on the sensors you actually have.

## Decisions taken beyond the plan text (all reversible)

* **Application DB** `storage/app/aerosoil_app.db` (not under `storage/databases`, which the telemetry manager scans).
* **No default plant profile.** Nothing invents agronomic values: pump ON and AUTO are refused until a validated
  profile exists. `python -m tools.seed_dev_environment` saves clearly-labelled simulator placeholders.
* **Operator context for the model**: `PUT /api/ai/context`, audited at `warning` severity.
* **Acknowledging an alert** counts as the user taking ownership: Manual Assist will not override it.
* **AUTO guard**: an AI `ON` is rejected when moisture ≥ stop threshold; with AI unavailable/unsure AUTO never starts the pump but still stops at the stop threshold.
* **Safety on unconfirmed ON**: if an ON command times out unconfirmed, a SAFETY OFF is sent.
* **Emergency stop** endpoints added (top of the plan's priority order).
* **Leases** in the DB prevent a second subscriber/controller (plan 10: "avoid duplicate subscribers").
* **Single shared API token** instead of a user system; actor names come from the credential.
* **Health**: new checks are under a new top-level `components` key, because an existing test pins
  `services` to exactly `{database, mqtt_broker, devices}`. Components only affect the overall status when the runtime is enabled.
* **Default MQTT broker is now `localhost`** everywhere (was `broker.hivemq.com` in the subscriber, `localhost` in health).
  Public-broker defaults let anyone publish pump commands.
* **History API** filters/pages in SQL (`offset`, `next_offset`); `get_latest_telemetry` no longer loads whole databases.
* `scikit-learn` pinned to 1.6.1 in `requirements.txt`; the loader refuses other major.minor versions.
* Edited existing files keep their CRLF line endings; new files use LF.

## Known limits / not done

* No authentication model beyond a shared token; CORS defaults to `*` (set `CORS_ALLOWED_ORIGINS`).
* If the raw archive write fails the message is still processed (CRITICAL event, lineage row without a raw id).
* Primary-telemetry and application databases are separate files, so a crash between "reading saved" and "lineage
  recorded" is possible; `lineage.reconcile` and `RAW` status make it detectable, not impossible.
* Device clock skew: freshness uses the device timestamp (as `/api/health` already did).
* No frontend exists in the repo (`02_software/frontend` is empty); the APIs are polling-friendly.
* The plan's values that need evidence (thresholds, grace periods, max runtime, freshness, ack timeout, real
  NPK availability, retention) are configuration, not constants; the numbers in tests and the dev seed are placeholders.
* Hardware validation (WP-10) is untouched.
