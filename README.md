<p align="center">
  <img src="02_software/frontend/assets/AEROSOIL_Droplet_Impact_loop.gif" alt="AeroSoil loop logo (droplet impact)" width="720">
</p>

<p align="center">
  <img src="02_software/frontend/assets/AeroSoil_Logo.png" alt="AeroSoil logo" width="320">
</p>

<h1 align="center">AeroSoil: Smart Irrigation & Soil Monitoring Platform</h1>

<p align="center">
  Automated precision irrigation built on an ESP32 station, a Modbus soil sensor, an MQTT + FastAPI backend,
  a web dashboard and a soil-moisture AI.
</p>

---

## What the system does

An ESP32 station reads a soil sensor every few seconds and publishes the readings over MQTT. The backend validates and
stores them, decides (rule-based) when the pump must run, and is the **only** component allowed to command the pump.
The AI forecasts how soon the soil will reach the watering threshold and recommends; it never commands anything.
The web dashboard shows everything live and lets the operator switch modes, command the pump and read the logs.

```
                         ┌──────────────────────── 02_software ────────────────────────┐
 SN-3002-TR-ECTH         │                                                              │
  soil sensor            │   subscriber ─▶ validate ─▶ telemetry DB     03_ai           │
      │ RS485/Modbus     │       ▲                        │          (new AI package)   │
      ▼                  │       │ MQTT                   ▼               │             │
 ┌─────────────┐  Wi-Fi  │   ┌───────┐   DecisionEngine ◀─ AiService ◀────┘             │
 │ ESP32 + OLED│◀═MQTT══▶│   │broker │        │ request(ON|OFF)                         │
 │ + relay     │ (ack)   │   └───────┘        ▼                                         │
 └─────────────┘         │              PumpController ──▶ MQTT command ──▶ ESP32      │
   01_hardware           │                    ▲                                         │
                         │      FastAPI REST API  ◀── polling ── web frontend           │
                         └──────────────────────────────────────────────────────────────┘
```

## Repository architecture

| Folder | System | Content |
|---|---|---|
| `01_hardware/` | **Hardware** | PlatformIO firmware for the ESP32 (`firmware/`), wiring document, pin map and connection diagram (`circuits/`), hardware requirements (`REQUIREMENTS.md`). |
| `02_software/backend/` | **Software: backend** | MQTT subscriber, validation and storage, FastAPI REST API, pump controller, decision engine (AUTO / MANUAL / Manual Assist), alerts, unified event log, ESP32 and scenario simulators, AI dataset simulator, tests. |
| `02_software/frontend/` | **Software: frontend** | Build-free web app (plain ES modules + CSS): landing, login, onboarding, dashboard, structure, health, log, settings and about pages, with 3D scenes (Three.js). |
| `03_ai/` | **AI (new)** | Soil-moisture AI: *time to the start threshold* model and *no-irrigation moisture forecast* model, recommendation engine, training pipeline, versioned model artifacts, evaluation reports. Used by the backend. |
| `03_ai_legacy/` | **AI (legacy)** | The previous pump ON/OFF KNN classifier. Retired: the backend no longer loads it. Kept unchanged for history and reference. |
| `docs/` | Project docs | `SETUP.md` (run order on Windows) and `FRONTEND_IMPLEMENTATION_REPORT.md`. |
| `.github/workflows/` | CI | Runs the backend test suite on every push and on pull requests to `main`. |

### 1. Hardware (`01_hardware/`)

* **Controller:** ESP32 DevKit (`esp32dev`), Arduino framework, Wi-Fi + MQTT + NTP.
* **Soil sensor:** SN-3002-TR-ECTH over RS485 / Modbus RTU through a MAX485 module. Seven values: moisture, temperature, EC, pH, N, P, K.
* **Display:** 128×32 OLED (SSD1306, I²C `0x3C`, U8g2). Fixed lines show `PUMP: ON|OFF` and `MODE: SIMULATION|PHYSICAL`.
* **Pump interface:** 1-channel 5 V relay on GPIO25 (active-HIGH). `ENABLE_PHYSICAL_PUMP` selects simulation (`0`, the documented default) or the real relay output (`1`).
* **Firmware features:** non-blocking sensor polling, telemetry schema v2, pump command validation, cached ACKs with retry, device failsafe (max ON time), colored `[PUMP]` logs.
* **Environments:** `esp32dev`, `esp32dev-sim` (fake sensor readings), `native` (host unit tests), `native-physical-label`.

Pin map (ESP32 Dev Module), identical to `firmware/include/config.h`:

| Function | GPIO | Interface | Notes |
| :--- | :--- | :--- | :--- |
| RS485 receive (MAX485 RO) | GPIO16 (RX2) | UART2 | divider needed if the MAX485 runs at 5 V |
| RS485 transmit (MAX485 DI) | GPIO17 (TX2) | UART2 | Modbus requests |
| RS485 direction (DE + RE) | GPIO4 | Digital out | HIGH = transmit, LOW = receive |
| SSD1306 OLED SDA | GPIO21 | I²C data | `0x3C` |
| SSD1306 OLED SCL | GPIO22 | I²C clock | |
| Relay module IN (pump) | GPIO25 | Digital out | 5 V relay, active-HIGH |

Details: `01_hardware/REQUIREMENTS.md`, `01_hardware/firmware/README.md`, `01_hardware/circuits/wiring/WIRING.md`.

### 2. Software (`02_software/`)

**Backend** (Python, FastAPI, paho-mqtt, SQLite):

* Telemetry pipeline: raw archive → validation (schema v2) → primary database, with invalid-record handling, failed-message recovery, duplicate/conflict detection and per-message lineage.
* `PumpController` is the single authority for the pump. Commands have a lifecycle (`requested → published → acknowledged → confirmed`), a **Response Block** (`PENDING / CONFIRMED / REJECTED / TIMEOUT / FAILED`), ACK idempotency, re-delivery and latency measurements.
* Modes: AUTO (rule-based, works without the AI), MANUAL (alerts only) and Manual Assist.
* Safety that cannot be disabled: max runtime, daily cap, stale-data stop, unconfirmed-ON → OFF, emergency stop.
* REST API under `/api/health`, `/api/telemetry`, `/api/pump`, `/api/settings`, `/api/plant`, `/api/alerts`, `/api/ai`, `/api/logs`; optional shared token (`API_AUTH_TOKEN`).
* Simulators: ESP32 station simulator with 16 scenarios, invalid-telemetry simulator, AI dataset simulator.

**Frontend** (plain ES modules, no build step): 9 pages (`#/`, `#/login`, `#/onboarding`, `#/dashboard`, `#/structure`, `#/health`, `#/log`, `#/settings`, `#/about`), polling the real REST API, mock browser-only login, Playwright end-to-end tests.

Details: `02_software/README.md`, `02_software/backend/docs/CONTROL_PLANE.md`, `02_software/frontend/README.md`.

### 3. AI, new (`03_ai/`)

* `time_to_start` 1.0.0: time until the soil reaches the start threshold (P10 / P50 / P90) and calibrated 15 / 30 / 60-minute watering-need probabilities.
* `moisture_forecast_no_irrigation` 1.0.0: moisture at +15 / +30 / +60 minutes assuming the pump stays OFF.
* `soil_moisture_forecaster` 1.0.0: the first forecaster, kept as history (it forecasted the closed-loop future).
* A recommendation engine turns the predictions into notices (`WATERING_REQUIRED_SOON` is a forecast; `WATERING_REQUIRED` and `STOP_WATERING` are real threshold events).
* Models are loaded only after SHA-256 and scikit-learn version checks (`scikit-learn==1.9.1`).
* Rules: the AI only predicts and recommends; the backend rule layer owns threshold events and every pump command. Results come from simulator data (prototype).

### 4. AI, legacy (`03_ai_legacy/`)

The old pump ON/OFF KNN classifier (`IterativeImputer → MinMaxScaler → KNN k=3`, `scikit-learn==1.6.1`). It has been **replaced by `03_ai/`** and is not loaded by the backend. It keeps its own `requirements.txt` and README, and cannot share an environment with the new AI (different scikit-learn version).

## Quick start

Run order (details and Windows commands in `docs/SETUP.md`):

```bash
# 1. MQTT broker (local Mosquitto, authenticated for anything beyond isolated tests)

# 2. Backend (needs Python 3.12 or newer)
cd 02_software/backend
python -m pip install -r requirements.txt
cp .env.example .env            # set MQTT_BROKER, API_AUTH_TOKEN, ...
python -m uvicorn api.main:app --reload --env-file .env      # http://127.0.0.1:8000  (docs at /docs)

# 3. Frontend (needs Node.js 18 or newer)
cd ../frontend
npm run vendor                  # once: places Three.js (needs internet once)
npm start                       # http://127.0.0.1:5173   (login: admin / 123456, browser-only mock)

# 4. ESP32 (PlatformIO)
cd ../../01_hardware/firmware
cp include/secrets.example.h include/secrets.h     # Wi-Fi + MQTT settings
pio run -e esp32dev -t upload && pio device monitor -b 115200
```

No hardware? Use the simulator: `python -m simulators.mock_esp32 --list` from `02_software/backend`.

## Requirements at a glance

| Part | Requirements | File |
|---|---|---|
| Backend + new AI | Python 3.12+, `fastapi`, `uvicorn`, `paho-mqtt`, `pydantic` 2, `scikit-learn==1.9.1`, `scipy`, `numpy`, `pandas`, `joblib`, `pytest`, `httpx` | `02_software/backend/requirements.txt` |
| Frontend | Node.js 18+, `three@0.160.0` (vendored once), `playwright` (tests only) | `02_software/frontend/package.json` |
| Firmware | PlatformIO Core, `espressif32`, PubSubClient `^2.8`, U8g2 `^2.35.0` | `01_hardware/firmware/platformio.ini` |
| New AI (standalone) | `scikit-learn==1.9.1`, `scipy`, `numpy`, `pandas`, `joblib`, `pytest` | `03_ai/requirements.txt` |
| Legacy AI (standalone) | `scikit-learn==1.6.1`, `joblib`, `numpy`, `pandas` | `03_ai_legacy/requirements.txt` |

## Safety

* The pump is commanded only by the backend `PumpController`. The AI and the frontend never talk to the pump directly.
* The firmware pump mode is simulation by default (`ENABLE_PHYSICAL_PUMP 0`): commands are validated and acknowledged, GPIO25 is not driven. The display, logs and ACK always show the active mode.
* OFF is always accepted. ON needs a synchronised clock, an unexpired command, a valid plant profile and fresh telemetry.
* A public MQTT broker lets anyone publish pump commands: use it for throw-away tests only.

## Documentation map

| Topic | File |
|---|---|
| Run order on Windows | `docs/SETUP.md` |
| Frontend report | `docs/FRONTEND_IMPLEMENTATION_REPORT.md` |
| Backend status | `02_software/backend/IMPLEMENTATION_STATUS.md` |
| Control plane and API | `02_software/backend/docs/CONTROL_PLANE.md` |
| Settings reference | `02_software/backend/docs/SETTINGS_REFERENCE.md` |
| Testing guide | `02_software/backend/TESTING_GUIDE.md` |
| Firmware | `01_hardware/firmware/README.md` |
| Wiring | `01_hardware/circuits/wiring/WIRING.md` |
| New AI | `03_ai/README.md`, `02_software/backend/docs/ai_plan/` |
| Legacy AI | `03_ai_legacy/README.md` |
