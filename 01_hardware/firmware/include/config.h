#pragma once
/*
 * Hardware and system configuration for the AeroSoil station.
 *
 * Wiring (from the sensor wiring guide):
 *   SN-3002-TR-ECTH  A (yellow) / B (blue) -> MAX485 A / B       (never straight to the ESP32 or relay)
 *   MAX485 RO -> GPIO16 (RX2)   use a voltage divider when the MAX485 runs at 5 V
 *   MAX485 DI -> GPIO17 (TX2)
 *   MAX485 DE + RE (tied together) -> GPIO4   HIGH = transmit, LOW = receive
 *   OLED 128x32 I2C: SDA -> GPIO21, SCL -> GPIO22 (3.3 V)
 *   Relay module IN -> GPIO25   (the pump is connected to COM/NO/NC only)
 *   ONE common GND between power supply, sensor, MAX485 and ESP32.
 */

#include <stdint.h>

/* ---------------------------------------------------------------- device */
#define DEVICE_ID "esp32_station_01"

/* ---------------------------------------------------------------- pins */
#define PIN_RS485_RX      16
#define PIN_RS485_TX      17
#define PIN_RS485_DE_RE    4
#define PIN_I2C_SDA       21
#define PIN_I2C_SCL       22
#define PIN_RELAY         25
#ifndef RELAY_ACTIVE_LEVEL
#define RELAY_ACTIVE_LEVEL 0   /* This relay module is active-HIGH (HIGH = energised, LOW = off). */
#endif

/* ---------------------------------------------------------------- OLED
 * Library: U8g2, driver SSD1306_128X32_UNIVISION (hardware I2C). On the ESP32 U8g2 uses the board's
 * default I2C pins, which are the ones used here (SDA = GPIO21, SCL = GPIO22). */
#define OLED_WIDTH        128
#define OLED_HEIGHT        32
#define OLED_I2C_ADDRESS 0x3C
#define DISPLAY_LINES       4
#define DISPLAY_X_OFFSET 4
#define DISPLAY_COLUMNS    21  /* 128 px / 6 px font */

/* ---------------------------------------------------------------- Modbus RTU */
#ifndef MODBUS_BAUD
#define MODBUS_BAUD         4800   /* the sensor supports 4800 or 9600 bps: set the one your sensor uses */
#endif
#ifndef MODBUS_SLAVE_ID
#define MODBUS_SLAVE_ID        1   /* default device address 0x01 */
#endif
#define MODBUS_FUNCTION_READ_HOLDING 0x03
#define MODBUS_TIMEOUT_MS    500

/*
 * Register map.
 * ORDER confirmed by the project owner: moisture, temperature, EC, pH, N, P, K (7 consecutive registers).
 * Still an assumption: the FIRST register address (0x0000 is the usual one) - the wiring guide does not list
 * addresses. If the address is wrong the sensor answers with a Modbus error / nothing, or the values fall
 * outside the allowed ranges: the OLED then shows SENSOR: ... and NOTHING is published.
 * Check the first real reading against known conditions (SENSOR_DUMP_RAW 1 prints the raw registers).
 */
#define SENSOR_REG_START        0x0000
#define SENSOR_REG_COUNT        7
#define SENSOR_REG_MOISTURE     0
#define SENSOR_REG_TEMPERATURE  1   /* signed 16-bit */
#define SENSOR_REG_EC           2
#define SENSOR_REG_PH           3
#define SENSOR_REG_NITROGEN     4
#define SENSOR_REG_PHOSPHORUS   5
#define SENSOR_REG_POTASSIUM    6
#ifndef SENSOR_REGISTER_MAP_VERIFIED
#define SENSOR_REGISTER_MAP_VERIFIED 1   /* 0 = show readings but do not publish them */
#endif

/* Scaling: raw value / divisor. EC and NPK are passed through exactly as read (decision: EC is NOT divided by 10). */
#define SCALE_MOISTURE_DIVISOR    10.0f
#define SCALE_TEMPERATURE_DIVISOR 10.0f
#define SCALE_PH_DIVISOR          10.0f

/* Does this sensor variant measure them? If 0 the field is sent as null (never as zero). */
#ifndef SENSOR_HAS_EC
#define SENSOR_HAS_EC  1
#endif
#ifndef SENSOR_HAS_NPK
#define SENSOR_HAS_NPK 1
#endif

/* Development helpers */
#ifndef SENSOR_SIMULATION
#define SENSOR_SIMULATION 0  /* 1 = generate fake readings (test MQTT/backend without the sensor) */
#endif
#ifndef SENSOR_DUMP_RAW
#define SENSOR_DUMP_RAW   0  /* 1 = print raw Modbus registers on Serial */
#endif

/* ---------------------------------------------------------------- schema v2 limits (schemas/telemetry.schema.json) */
#define SCHEMA_VERSION            2
#define LIMIT_MOISTURE_MIN        0.0f
#define LIMIT_MOISTURE_MAX      100.0f
#define LIMIT_TEMPERATURE_MIN   -40.0f
#define LIMIT_TEMPERATURE_MAX    80.0f
#define LIMIT_PH_MIN              0.0f
#define LIMIT_PH_MAX             14.0f
#define LIMIT_EC_MAX          20000
#define LIMIT_NPK_MAX          1999

/* ---------------------------------------------------------------- timing */
#ifndef SENSOR_INTERVAL_MS
#define SENSOR_INTERVAL_MS     5000UL
#endif
#define DISPLAY_INTERVAL_MS    1000UL
#define WIFI_RETRY_MS         10000UL
#define MQTT_RETRY_MIN_MS      2000UL
#define MQTT_RETRY_MAX_MS     30000UL

/* ---------------------------------------------------------------- command path (latency / reliability) */
/* PubSubClient connect() and its reads block for up to MQTT_SOCKET_TIMEOUT_S (library default: 15 s). While it
 * blocks, loop() cannot run pump_tick() either, so the timeout is kept short. */
#define MQTT_SOCKET_TIMEOUT_S      3
#define MQTT_KEEPALIVE_S          15
/* The ESP32 Wi-Fi radio sleeps between AP beacons by default (modem sleep), which delays packets coming FROM the
 * broker by up to a beacon/DTIM interval. This station is mains powered, so the radio is kept awake. Set to 0 to
 * restore the default power-saving behaviour. */
#ifndef WIFI_DISABLE_MODEM_SLEEP
#define WIFI_DISABLE_MODEM_SLEEP 1
#endif
/* Application-level ACK delivery: ACKs are published with QoS 0 (PubSubClient limitation), so a failed publish is
 * retried from loop() and the backend re-delivers an unanswered command (the device answers duplicates with the
 * cached ACK without acting again). */
#define PUMP_ACK_RETRY_INTERVAL_MS  1000UL
#define PUMP_ACK_MAX_ATTEMPTS       5
#define PUMP_ACK_RETRY_WINDOW_MS    25000UL
/* After a pump state change an extra sensor read + telemetry is triggered (not before this many ms since the
 * previous read) so the backend sees the new state without waiting for the regular interval. */
#define STATE_CHANGE_TELEMETRY_MIN_MS 1000UL
/* Non-blocking Modbus: a frame is complete after this much silence on the bus (3.5 characters at 4800 bps is ~8 ms). */
#define MODBUS_FRAME_GAP_MS         20UL
/* RS485 driver-enable is released this long after the last request byte has had time to leave the UART. */
#define MODBUS_TX_GUARD_MS           2UL
/* How long one OLED page of sensor values is shown before the next one (pump state + mode are always visible). */
#define DISPLAY_PAGE_MS             3000UL
/* Serial summary of the longest gap between two mqtt_loop() calls (the number that decides command latency). */
#define LOOP_GAP_REPORT_MS         30000UL

/* ---------------------------------------------------------------- time (NTP) */
#define NTP_SERVER_1 "pool.ntp.org"
#define NTP_SERVER_2 "time.google.com"
/* An unsynchronised ESP32 clock reports a date near 1970. Anything earlier than 2023-11-14 is not a real time. */
#define MIN_VALID_UNIX_TIME 1700000000LL

/* ---------------------------------------------------------------- MQTT topics (same defaults as the backend) */
#define TOPIC_TELEMETRY "smart-irrigation/telemetry"
#define TOPIC_PUMP_COMMAND "smart-irrigation/actuators/pump"
#define TOPIC_PUMP_ACK "smart-irrigation/actuators/pump/ack"
#define MQTT_BUFFER_SIZE 768

/* ---------------------------------------------------------------- pump */
/*
 * (Every option guarded by #ifndef can also be set with -D in platformio.ini build_flags.)
 *
 * 0 (default): the pump is SIMULATED. Commands are validated, acknowledged and reflected in the
 *    reported state, but GPIO25 is never driven. Enable physical control only after the hardware
 *    validation with a responsible supervisor.
 */
#ifndef ENABLE_PHYSICAL_PUMP
#define ENABLE_PHYSICAL_PUMP 1
#endif
/* Terminal colours for the [PUMP] log lines (ANSI escape sequences, pump messages only).
 * 1 = coloured: use a terminal that renders ANSI. For `pio device monitor` this needs `monitor_raw = yes`
 *     (already set in platformio.ini): PlatformIO's default filter strips the ESC character and you would see
 *     "[36m...[0m" instead of colours.
 * 0 = plain text, for the Arduino IDE monitor or any viewer that prints escape codes literally. */
#ifndef PUMP_LOG_COLOR
#define PUMP_LOG_COLOR 1
#endif
/* Last-resort limit on the device in case the backend disappears while the pump is ON.
 * PLACEHOLDER: set it after hardware validation. The real limits live in the backend's plant profile. */
#ifndef PUMP_DEVICE_MAX_ON_MS
#define PUMP_DEVICE_MAX_ON_MS 300000UL
#endif
