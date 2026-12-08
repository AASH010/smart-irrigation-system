# AeroSoil station firmware (ESP32)

Reads the **SN-3002-TR-ECTH** soil sensor (RS485 / Modbus RTU through a MAX485), builds the telemetry
message defined by **`02_software/backend/schemas/telemetry.schema.json` (schema v2)**, publishes it over MQTT,
shows the state on a 128×32 OLED (U8g2), and answers pump commands from the backend.

```
sensor ──Modbus──▶ sensor.cpp ─▶ telemetry.cpp (JSON, schema v2) ─▶ mqtt_manager.cpp ─▶ broker ─▶ backend
                                       ▲ time_manager.cpp (NTP, UTC)
backend ─▶ broker ─▶ mqtt_manager.cpp ─▶ pump.cpp (validate, SIMULATED pump) ─▶ ack ─▶ backend
```

## Read this first (what is confirmed and what is not)

1. **Register map.** The register **order** was confirmed by the project owner: moisture, temperature, EC, pH,
   N, P, K (7 consecutive registers), so `SENSOR_REGISTER_MAP_VERIFIED` is `1`. **Not confirmed:** the address of
   the first register (`SENSOR_REG_START`, `0x0000` is the usual one; the wiring guide lists no addresses), the
   baud rate (4800 or 9600) and the slave id (default 1). A wrong start address shows up as `SENSOR: ...` on the
   OLED (no response / Modbus error) or as values outside the allowed ranges, and then **nothing is published**.
   Check the first real readings against known conditions (dry air, a glass of water, a known pH buffer;
   `-DSENSOR_DUMP_RAW=1` prints the raw registers). Set the flag back to `0` to show readings without publishing.
2. **The pump is simulated.** `ENABLE_PHYSICAL_PUMP` is `0`: commands are validated and acknowledged and the
   reported state follows them, but GPIO25 is never driven. The relay is **active-HIGH**: HIGH energises
   it, LOW is off (`RELAY_ACTIVE_LEVEL 1`). The pin is set to the OFF level *before* it becomes an output, so the relay
   never sees a HIGH glitch at boot. Enable physical control only after supervised hardware validation.

## Wiring

Full wiring document, diagram, bill of materials and bring-up checklist: `01_hardware/circuits/wiring/WIRING.md` and
`01_hardware/circuits/schematics/wiring_diagram.svg`.

| Part | Pin / wire | Connects to | Note |
|---|---|---|---|
| Power supply | + | sensor brown wire (+ relay supply) | sensor accepts 5–30 V |
| Power supply | GND | **common GND** of every part | essential for stable RS485 |
| Sensor | brown (VCC) / black (GND) | supply + / common GND | with a cut USB cable use red (+5 V) and black only; insulate white and green |
| Sensor | yellow (A) / blue (B) | MAX485 A / B | **never** directly to the ESP32 or the relay |
| MAX485 | RO | GPIO16 (RX2) | **voltage divider** if the MAX485 runs at 5 V (GPIO is 3.3 V) |
| MAX485 | DI | GPIO17 (TX2) | Modbus requests from the ESP32 |
| MAX485 | DE + RE (tied) | GPIO4 | HIGH = transmit, LOW = receive |
| OLED 128×32 | SDA / SCL | GPIO21 / GPIO22 | 3.3 V, I²C 0x3C; **U8g2** library, driver `SSD1306_128X32_UNIVISION` |
| Relay module | IN | GPIO25 | active-**HIGH**; the pump goes on COM / NO / NC only |

(This replaces the earlier placeholder firmware, which assumed analog sensors, a DS18B20 and relay pin 26.)

## Setup

```bash
cd 01_hardware/firmware
cp include/secrets.example.h include/secrets.h     # then edit Wi-Fi + MQTT settings (never commit secrets.h)
pio run                                            # build
pio run -t upload && pio device monitor            # flash and watch Serial (115200)
```

* **Bench mode, no sensor attached:** `pio run -e esp32dev-sim -t upload` generates plausible fake readings so
  Wi-Fi, NTP, MQTT and the backend can be tested end to end.
* **Broker:** a public broker on port 1883 is for throw-away tests only (unencrypted; anyone could publish pump
  commands). Use your own authenticated broker.
* **Time:** nothing is published until the first NTP sync (an unsynchronised ESP32 reports ~1970).

## The message (schema v2)

```json
{"schema_version":2,"device_id":"esp32_station_01","timestamp":1790000000,
 "sensors":{"soil_moisture_pct":45.5,"soil_temperature_c":24.5,"soil_ec_us_cm":1200,"soil_ph":6.8,
            "nitrogen_mg_kg":40,"phosphorus_mg_kg":20,"potassium_mg_kg":30},
 "actuators":{"pump_state":false}}
```

| Field | Conversion done by the firmware |
|---|---|
| moisture, temperature, pH | raw register ÷ 10 (temperature is a signed 16-bit value) |
| EC (µS/cm), N, P, K | raw value exactly as the sensor reports it (EC is **not** divided by 10) |
| unavailable EC/NPK | `null` (never 0), controlled by `SENSOR_HAS_EC` / `SENSOR_HAS_NPK` |

A reading outside the schema limits (or with an unsynchronised clock) is **never published**. Sample messages in
`test/fixtures/` are checked against the backend schema by the backend's own test suite.

## Pump commands

Topics (same defaults as the backend): telemetry `smart-irrigation/telemetry`, commands
`smart-irrigation/actuators/pump`, acknowledgements `smart-irrigation/actuators/pump/ack`.

* **OFF is always applied** (safe direction), even if the command is expired or the clock is not synchronised.
* **ON** is applied only with a synchronised clock and an unexpired command; otherwise it is rejected with
  `time_not_synced` / `expired`.
* The same `command_id` is answered with the same acknowledgement and executed once.
* The acknowledgement carries `result`, `reason`, `reported_state` and `timestamp`; the backend confirms a command
  only when the reported state matches.
* **Device failsafe:** if the pump stays ON longer than `PUMP_DEVICE_MAX_ON_MS` (a placeholder: set it after
  validation) it is switched OFF even if the backend has disappeared.
* PubSubClient publishes with QoS 0, so a lost acknowledgement is handled by the backend's ack timeout.

## Pump state, mode, logs and command latency

**Three separate things.** The *logical pump state* (`pump_is_on()`) is a software state and is also tracked in simulation. The *physical output* (the relay GPIO) is driven only when `ENABLE_PHYSICAL_PUMP == 1`; the default is `0`. The *operating mode* is derived from that same macro by `pump_mode_name()` (`SIMULATION` / `PHYSICAL`); the display, the logs and the ACK all use that one function, so there is no separate mode variable that can disagree with the configuration.

**Display (128x32, four lines).** The two lower lines are fixed and always show `PUMP: ON|OFF  W+ M+ T+` and `MODE: SIMULATION|PHYSICAL`. The two upper lines alternate every `DISPLAY_PAGE_MS` between the sensor values and `N/P/K` plus the last pump event (`CMD: OK ON`, `CMD: REJ expired`, `CMD: FAILSAFE OFF`). The screen is redrawn immediately after every pump event and failsafe, otherwise once a second.

**Logs.** Every pump line starts with `[PUMP][TAG]`. With `PUMP_LOG_COLOR 1` the pump lines (only those) are wrapped in ANSI colours and reset at the end of the line: RX cyan, ACCEPTED green, STATE bright green, ACK magenta, REJECTED red, FAILSAFE yellow, MODE bright blue, SIMULATION magenta, PROCESS grey, LATENCY bright cyan. `platformio.ini` sets `monitor_raw = yes` because PlatformIO's default monitor filter strips the ESC character. For a viewer that prints escape codes literally (Arduino IDE monitor), build with `-DPUMP_LOG_COLOR=0`.

**Latency.** `loop()` no longer waits for the sensor: `modbus_poll.cpp` is a state machine stepped once per loop iteration, so `mqtt_loop()` runs between the steps. The reconnect path uses a 3 s socket timeout (the library default is 15 s and blocks `pump_tick()`), Wi-Fi modem sleep is off (`WIFI_DISABLE_MODEM_SLEEP`), and the ACK is published before the command's log lines are printed. `[LOOP]` prints the longest gap between loop iterations every 30 s: that number is the worst-case wait of an incoming command, and it is what to check on the real board.

**ACK delivery.** PubSubClient publishes QoS 0 only, so a `true` return means "written to the socket". Failed publishes are retried by `ack_retry.cpp`; a lost ACK is recovered by the backend re-delivering the command, which the device answers with the cached ACK without acting twice. PubSubClient does not read SUBACK, so `[MQTT] ... SUBSCRIBE ... sent` means the packet was written, not that the broker accepted it.

## Tests

```bash
pio test -e native        # runs on your computer, no hardware
```

| Suite | Covers |
|---|---|
| `test_modbus` | CRC16 (vectors computed independently), request framing, response parsing, corrupted/exception frames |
| `test_sensor` | confirmed register order, scaling from the wiring guide, signed temperature, every schema limit, null handling |
| `test_telemetry` | exact JSON vs. fixtures, `null` not zero, rejection of invalid values/clock, escaping, small buffers |
| `test_pump` | command parser (malformed, nested, oversized), accept/reject rules, OFF-always, duplicates, failsafe, `millis()` rollover, active-HIGH relay levels |
| `test_display` | screen content and width, dashes for unavailable values, fault display |

### What has and has not been verified

* The pure logic above was compiled with g++ and the 36 tests pass; deliberate bugs injected into the CRC, the pH
  scaling and the expiry check made them fail, so they do detect errors. (They were run with a minimal stand-in for
  Unity, because PlatformIO was not available; `pio test -e native` uses the real Unity.)
* The ESP32-only code (Wi-Fi, MQTT, OLED via U8g2, Serial2/RS485, NTP, relay) was only **syntax-checked against stub
  headers** in four configurations (the U8g2 and PubSubClient calls follow their documented APIs but were not compiled
  against the real libraries). **It has never run on a board.** Expect to debug wiring, baud rate, slave id,
  register map and relay polarity on the bench.
