# AeroSoil control plane

How telemetry becomes pump decisions, and why a pump command is never "just an MQTT publish".

```
simulator / ESP32 ──MQTT──▶ subscriber ──▶ raw archive ─▶ validate ─▶ primary DB
                               │                 │                        │
                               └─ lineage + unified event log (same app DB transaction) ◀─┘
                                                 │ new valid reading
                                                 ▼
                          DecisionEngine (AI recommendation, AUTO / MANUAL / Manual Assist)
                                                 │ request(ON|OFF, source, reason)
                                                 ▼
                       PumpController  ← API (/api/pump/commands), watchdog, emergency stop
                                                 │ the ONLY publisher
                                                 ▼
                         MqttActuator ──MQTT──▶ device ──ack──▶ PumpController (confirmation)
```

All settings and inputs a person must provide are listed in `SETTINGS_REFERENCE.md`.

## Telemetry contract

Messages follow `schemas/telemetry.schema.json` (**schema v2**, with EC and `schema_version`). The simulator, the
firmware and the AI feature contract are tested against that one file (`tests/test_schema_v2.py`).

## One authority for the pump

`services/pump_controller.py`. API routes, AUTO, Manual Assist, the watchdog and emergency stop all
call `PumpController.request()`. The AI package and the decision engine contain no MQTT code.

Admission rules (reject codes are a stable API contract): source/mode (`USER` ON is refused in AUTO,
`AUTO` only in AUTO, `MANUAL_ASSIST` only in MANUAL with Manual Assist on, `SAFETY` can never start the
pump), emergency stop, active plant profile, safety override, telemetry present/fresh/usable, already in
state, command in flight, cooldown (`min_off_s`), daily cap. **OFF is always allowed** (any source, any mode,
stale data, emergency stop).

Lifecycle: `requested → accepted → published → acknowledged → confirmed`, or `rejected | timed_out | failed`.
**Published ≠ confirmed.** A command is confirmed only when the device acknowledgement carries the matching
`reported_state`, or a later telemetry reading reports it (`PUMP_CONFIRMATION_RULE`). `GET /api/pump/status`
exposes `commanded_state`, `reported_state`, `is_confirmed` and `confirmation`
(`confirmed | unconfirmed | unknown | mismatch`).

Mandatory safety (cannot be disabled, independent of mode and Manual Assist): maximum continuous runtime,
daily cap, stale/missing/invalid telemetry while ON, unconfirmed ON → OFF, reported-ON-while-OFF mismatch,
emergency stop, throttled OFF retries with a CRITICAL event when OFF cannot be confirmed. After a safety stop
ON is blocked until OFF is confirmed (and the cooldown has passed). Runtime accounting is persisted and is not
reset by mode switches.

Concurrency: an in-process lock plus a `BEGIN IMMEDIATE` SQLite transaction per admission; the MQTT publish
happens outside the lock so the network thread delivering acknowledgements is never blocked.

## Command Response Block

Every command (`POST /api/pump/commands`, `GET /api/pump/commands[/{id}]`, `GET /api/pump/status` -> `last_command`) carries a `response_block`. It only presents the existing lifecycle; it adds no second status system:

| lifecycle status | `command_status` | meaning |
|---|---|---|
| requested / accepted / published / acknowledged | `PENDING` | accepted or published, the ESP32 has not confirmed the state |
| confirmed | `CONFIRMED` | the ESP32 ACK (or telemetry) reported the desired state |
| rejected | `REJECTED` | by the controller or by the ESP32 (`rejected_by`, `reason`) |
| timed_out | `TIMEOUT` | no valid confirmation in time (a late ACK can still correct it) |
| failed | `FAILED` | publish failure or superseded |

HTTP 202 and the broker PUBACK mean "accepted for publication" only. `reported_state` is what the device reported (`reported_state_source`: `ack` or `telemetry`), never a copy of `desired_state`. `operating_mode` is what the device reported in its ACK (`SIMULATION` / `PHYSICAL`; `operating_mode_source`: `ack`, `last_known`, `unknown`). `latency_ms` separates `broker_publish` (backend to broker only), `ack_round_trip` (backend clock), `device_processing` (device `millis()`) and `created_to_confirmed`.

ACK handling is idempotent: a repeated, replayed or contradictory ACK does not rewrite a finished command or overwrite a newer reported state (`PUMP_ACK_DUPLICATE` event). A command with no ACK yet is re-published after `PUMP_REDELIVER_AFTER_S` (default 3 s, at most `PUMP_MAX_REDELIVERIES`, same id and expiry, never past the TTL); the device answers duplicates from its cache and does not act twice. There is no frontend in this repository, so the Response Block is exposed through the API only.

## Modes

* **First run: AUTO** (persisted choice afterwards). AUTO never silently activates: it needs a valid plant
  profile, a loaded model with its required inputs, fresh telemetry and no emergency stop
  (`GET /api/settings` → `auto_ready`, `auto_blockers`). Switching MANUAL → AUTO is refused with the blockers.
* **AUTO**: AI → backend validation (model status, confidence ≥ threshold, freshness, wetness guard
  `moisture < stop threshold`) → controller. If the AI is unavailable or unsure, AUTO never starts the pump;
  it still stops it once the stop threshold is reached.
* **MANUAL**: AI recommendations are advisory and are never executed. At `moisture ≤ start threshold` a
  `WATERING_REQUIRED` alert is raised, at `≥ stop threshold` with the pump on a `STOP_WATERING` alert (hysteresis:
  an alert stays open until watering started or the stop threshold was reached; one open alert per cycle, re-armed
  with `escalation_level + 1`). The user answers via the pump API, `POST /api/alerts/{id}/action`, or accepts an AI
  recommendation (`POST /api/ai/recommendations/{id}/respond`).
* **Manual Assist** (`manual_assist_enabled`, persisted): if an alert is neither answered nor acknowledged
  before its profile grace period, the engine re-checks the live condition and asks the controller with source
  `MANUAL_ASSIST` (recorded with trigger, elapsed grace, AI reference and command id). Disabled = keep
  alerting/escalating, never act. An *acknowledged* alert is the user taking ownership: no intervention.

## Data lineage and logs

* `telemetry_lineage`: one row per MQTT message with an **explicit state**: `RECEIVED, VALIDATING,
  SAVED_TO_DATASET, QUEUED_FOR_REPAIR, REPAIR_SAVED_TO_DATASET, DUPLICATE, INVALID, CONFLICT, FAILED_RETRYING,
  FAILED_NEEDS_ATTENTION`, raw record id and the primary DB row. **Dataset membership = state is
  `SAVED_TO_DATASET` or `REPAIR_SAVED_TO_DATASET`, never "absent from `reprocessed/`".**
* `system_events`: append-only unified log (triggers reject UPDATE/DELETE). State change + event commit in
  one transaction. If the write fails the event goes to a JSONL fallback file, a counter increases and
  `/api/health` shows `event_log: degraded` until `python -m tools.maintenance replay-events` runs.
* `storage/reprocessed/` stays the specialised repair/recovery audit (`GET /api/logs/reprocessed`, labelled as such).
* The workers' invalid/failed JSONL records carry `raw_record_id` and `lineage_id`, so later outcomes link back.
* Known limit: if the raw archive fails the subscriber still processes the message (a CRITICAL
  `RAW_ARCHIVE_FAILED` event is written and the lineage row has no raw id).

## Processes

`AEROSOIL_RUNTIME=full` (default): the process owns ingestion + control. Two DB leases (`ingestion`,
`control`) stop a second subscriber or controller from starting; a second API process falls back to
command-only. Run either `uvicorn api.main:app` (embedded) **or** `python subscriber.py` + an API with
`AEROSOIL_RUNTIME=api`. `disabled` = no MQTT (tests).

## Running everything with no hardware

```bash
pip install -r requirements.txt
cp .env.example .env                      # point MQTT_BROKER at a LOCAL broker, e.g. mosquitto
python -m tools.seed_dev_environment --mode MANUAL    # simulation-only placeholder profile + AI context
uvicorn api.main:app                      # API + ingestion + control
python -m simulators.mock_esp32 --list
python -m simulators.mock_esp32 --scenario manual_no_response --interval 2 --speedup 30
curl localhost:8000/api/alerts            # alert appears when moisture reaches the start threshold
curl -X POST localhost:8000/api/pump/commands -H 'content-type: application/json' -d '{"desired_state": true}'
curl localhost:8000/api/pump/status       # commanded / reported / confirmed
curl 'localhost:8000/api/logs?category=pump'
```

## API summary

| Area | Endpoints |
|---|---|
| Pump | `POST /api/pump/commands` (202 = published, not confirmed; 409 refused; 503 not delivered), `GET /api/pump/status`, `GET /api/pump/commands[/{id}]`, `POST /api/pump/emergency-stop[/clear]` |
| Mode & settings | `GET /api/settings`, `PATCH /api/settings/mode`, `PATCH /api/settings` (Manual Assist, AI threshold) |
| Plant profile | `GET/PUT /api/plant/profile`, `GET /api/plant/profile/history` |
| Alerts | `GET /api/alerts?status=active|open|...`, `GET /api/alerts/{id}`, `POST …/acknowledge`, `POST …/action` |
| AI | `GET /api/ai/status`, `/recommendation`, `/recommendations`, `POST …/respond`, `GET/PUT /api/ai/context` |
| Logs | `GET /api/logs` (+ filters, cursor), `/api/logs/{id}`, `/api/logs/reprocessed`, `/api/logs/lineage`, `/api/logs/lineage/summary` |
| Telemetry / health | existing `GET /api/telemetry/latest|history` (now with `offset`, SQL-level date filtering), `GET /api/health/` (+ `components`) |

Auth: set `API_AUTH_TOKEN`; control, settings, alerts, AI and log endpoints then require `Authorization: Bearer …`
or `X-API-Key`. The actor recorded in the audit trail comes from the credential, never from the request body.
There is no user model yet (single shared token). Telemetry/health stay open.

## Operations

`python -m tools.maintenance backup|export-events|prune-events|replay-events|reconcile|audit-health`.
Pruning the append-only log is an explicit admin action: export, verify counts, delete in one transaction, audited.
