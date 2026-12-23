# AeroSoil --- SETUP

A guide to running the ESP32, Backend, Frontend, and Mosquitto on
Windows using PowerShell.

## 1. Running the ESP32

Open Terminal 1 in VS Code and run:

``` powershell
cd "D:\projects\uni.project AeroSoil\AeroSoilMAIN\smart-irrigation-system-git\01_hardware\firmware"
```
### clean

``` powershell
pio run -t clean
```

### Build

``` powershell
python -m platformio run -e esp32dev
```

### Upload

``` powershell
python -m platformio run -e esp32dev -t upload
```

### Serial Monitor

``` powershell
python -m platformio device monitor -b 115200
```

## 2. Running Mosquitto

Open Terminal 2 and run:

``` powershell
& "C:\Program Files\Mosquitto\mosquitto.exe" -c "C:\Program Files\Mosquitto\Settings\AEROSOIL.conf" -v
```

Leave this window open to monitor MQTT connections.

## 3. Running the Backend

Open Terminal 3 and run:

``` powershell
cd "D:\projects\uni.project AeroSoil\AeroSoilMAIN\smart-irrigation-system-git\02_software\backend"
```

Activate the virtual environment:

``` powershell
.\venv\Scripts\Activate.ps1
```

Then start the Backend:

``` powershell
cd /d "D:\projects\uni.project AeroSoil\AeroSoilMAIN\smart-irrigation-system-git\02_software\backend"

python -m uvicorn api.main:app --reload --env-file .env
```

> If the `venv` directory does not exist, do not create a new
> environment automatically. First verify the name and location of the
> virtual environment currently used by the project.

Install the dependencies (including the new AI dependencies from
`03_ai`, using `scikit-learn==1.9.1`):

``` powershell
python -m pip install -r requirements.txt
```

The Backend loads the new models from `03_ai`. The `03_ai_legacy`
directory is no longer used.

## 4. Running the Frontend

Open Terminal 4 and run:

``` powershell
# cd "D:\projects\uni.project AeroSoil\AeroSoilMAIN\smart-irrigation-system-git\02_software\frontend"
```

First-time setup only (requires an internet connection once to install
Three.js):

``` powershell
npm run vendor
```

Then start the application:

``` powershell
npm start
```

Open `http://127.0.0.1:5173`.

Login (mock authentication in the browser): `admin` / `123456`.

Requirements: Node.js 18 or later. See `02_software/frontend/README.md`
for details.

## 5. Startup Order

1.  Start Mosquitto.
2.  Start the Backend.
3.  Start the Frontend.
4.  Start the ESP32 and open the Serial Monitor.

## 6. MQTT Troubleshooting Notes

-   Keep the Mosquitto window open while testing.
-   Do not run a second Mosquitto instance as a Windows Service at the
    same time as the manually started instance during this test. We want
    to monitor a single broker only.
-   Do not change IP addresses or login credentials during testing
    unless the cause of the problem has been identified.
-   After startup, monitor:
    -   New lines in the Mosquitto window when the ESP32 attempts to
        connect.
    -   Lines beginning with `[MQTT]` in the Serial Monitor.
    -   Any errors displayed in the Backend window.

### ESP32 Connection Indicators

-   `state -2`: TCP connection to the Broker failed.
-   `state 4` or `state 5`: Authentication problem.
-   `[MQTT] connected`: The ESP32 successfully connected to MQTT. You
    can then proceed to check the Backend connection and message
    reception.

### Pump Logs in the Serial Monitor

Every pump-related line starts with `[PUMP][TAG]` and uses ANSI colors
(`monitor_raw = yes` is enabled in `platformio.ini`).

The display always shows the pump state (`PUMP: ON|OFF`) and the
operating mode (`MODE: SIMULATION|PHYSICAL`).

### Relay / pump bench test (pumpON_OFF)

Use this to test the ESP32, relay and pump on their own, without Mosquitto, the backend or the frontend.
It replaces the main firmware on the board, so stop the Serial Monitor (Ctrl+C) before uploading.

Build:

``` powershell
python -m platformio run -e pumpON_OFF
```

Upload:

``` powershell
python -m platformio run -e pumpON_OFF -t upload
```

Serial Monitor (type a command and press Enter):

``` powershell
python -m platformio device monitor -b 115200 --echo
```

Commands:

| Command | Action |
|---|---|
| `on` | Relay ON (pump runs). Turns OFF by itself after 60 s. |
| `on 5` | Relay ON for 5 seconds, then OFF automatically. |
| `off` | Relay OFF (pump stops). |
| `toggle` | Flip the current state. |
| `status` | Print the current state. |

When the test is done, flash the normal firmware again:

``` powershell
python -m platformio run -e esp32dev -t upload
```

------------------------------------------------------------------------
## 00. Running the ESP32 Simulator

The Backend includes a full ESP32 station simulator. It generates sensor telemetry, simulates soil-moisture changes, and handles pump commands in software.

**Important:** Run the simulator only with an isolated MQTT broker that is not connected to a physical ESP32. Keep physical pump control disabled (`ENABLE_PHYSICAL_PUMP=0`). The simulator is for software testing only.

Open Terminal 5 and navigate to the Backend directory:

```powershell
cd "D:\projects\uni.project AeroSoil\AeroSoilMAIN\smart-irrigation-system-git\02_software\backend"
```

Activate the Backend virtual environment:

```powershell
.\venv\Scripts\Activate.ps1
```

### List Available Scenarios

```powershell
python -m simulators.mock_esp32 --list
```

### Start the Normal Scenario

```powershell
python -m simulators.mock_esp32 --scenario normal
```

### Run a Scenario for a Limited Number of Cycles

```powershell
python -m simulators.mock_esp32 --scenario normal --cycles 10 --interval 2
```

### Run a Faster Simulation

```powershell
python -m simulators.mock_esp32 --scenario drying --interval 2 --speedup 30
```

### Available Scenarios

- `normal` — Normal sensor telemetry, including NPK values.
- `drying` — Soil moisture decreases over time.
- `watering` — Simulated pump starts ON and soil moisture increases.
- `manual_no_response` — Soil dries without a simulated user responding to the alert.
- `manual_user_on` — Simulates a user responding to a watering alert.
- `manual_user_off` — Simulates a user responding to a stop-watering alert.
- `auto_recommend_on` — Dry-soil conditions for AUTO testing.
- `auto_recommend_off` — Wet-soil conditions with the simulated pump ON.
- `low_confidence` — Sensor conditions for low-confidence testing.
- `stale_sensor` — Telemetry stops after a few messages.
- `invalid_sensor` — Periodic invalid and incomplete sensor readings.
- `npk_unavailable` — NPK readings are reported as null.
- `ec_unavailable` — EC readings are reported as null.
- `mqtt_disconnect` — Simulates MQTT disconnection and reconnection.
- `duplicate` — Publishes duplicate telemetry messages.
- `conflict` — Publishes conflicting readings with the same timestamp.
- `burst` — Publishes a batch of telemetry messages in each cycle.

Press `Ctrl + C` to stop the simulator.

**Note:** The simulator uses the MQTT settings loaded by the Backend from its environment configuration. Make sure those settings point to the isolated test broker before starting it. Do not run it on the same broker as a physical ESP32.