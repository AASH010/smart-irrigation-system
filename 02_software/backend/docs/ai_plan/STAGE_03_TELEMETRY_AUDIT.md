# Stage 03: Telemetry Audit

**Evidence:** `tests/test_plan_stage03_telemetry_audit.py` (31 tests). Messages from both simulators are pushed through the
**real ingestion code** (`subscriber.on_message`: raw archive, validation, SQLite storage, repository read) and the stored
result is compared with what was published.

## What is proven

| Plan item 5.2 | Result |
|---|---|
| All required fields present | The main simulator (5 physical scenarios) and the dataset generator emit complete Schema v2: 7 metrics + `pump_state` + `timestamp` + `device_id` + `schema_version`. Removing any field or adding an unknown one is rejected |
| Units and ranges | Per-metric boundary tests (lowest and highest accepted, just outside rejected, plus text, boolean, NaN, Inf): moisture %, temperature degC (-40..80), EC uS/cm (0..20000), pH (0..14), N/P/K mg/kg (0..1999) |
| Timestamp advances | strictly increasing in every experiment and scenario |
| No metric lost | all seven metrics are present and non-null in every generated message |
| `null` handling | allowed only for EC, N, P, K; rejected for moisture, temperature, pH. Unavailable sensors are emitted as `null` (scenarios `npk_unavailable`, `ec_unavailable`), stored as `NULL`, never as 0; in CSV an empty cell means null |
| Published = received = stored | 80 messages are stored with identical values (every metric, `timestamp`, `device_id`); the raw archive equals the published bytes exactly with status `valid/saved`; messages rebuilt from `raw_telemetry.csv` store identically |
| `pump_state` | True and False are stored correctly |
| Dedicated `device_id` | the dataset generator uses `ai_dataset_sim_01`, different from the firmware's `esp32_station_01` |

## What is NOT proven here (needs a live run)

* The network hop through a **real MQTT broker** (no broker was available in the working environment). Everything after message arrival is proven above.
* The physical ESP32.

Live verification, to be done once before final sign-off of stage 09:
1. Start a broker and the backend in `full` mode.
2. Run `python -m simulators.mock_esp32 --scenario normal --device-id ai_audit_01 --cycles 50`.
3. Check that 50 rows exist for that device (`GET /api/telemetry`), that every metric equals what was published, and that `invalid/` and `failed/` stay empty.

## Findings and risks

1. **Finding:** the main simulator's default device id is `esp32_station_01`, the same as the real firmware. The main simulator was not changed (plan rule 2). Operational fix: always pass `--device-id` (or `SIM_DEVICE_ID`). A test pins the current behaviour so a change is noticed.
2. **Telemetry rate:** the firmware publishes every 5 s; the dataset uses 60 s. Features are defined in minutes from real timestamps (latest reading at or before the wanted instant), so they do not depend on the interval, and each horizon (15/30/60 min) is far longer than twice either interval. **The provisional horizons 15/30/60 are kept.**
3. In production the backend must build the features from the 5 s readings with the same definition. This is a stage 09 requirement and will be tested there.
