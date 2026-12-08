/*
 * AeroSoil station firmware.
 *
 *   sensor (Modbus, non-blocking) -> telemetry JSON (schema v2) -> MQTT -> backend
 *   backend pump command -> MQTT -> validated -> (simulated) pump -> acknowledgement -> backend
 *
 * Read README.md first: the sensor register map must be verified before real readings are published.
 *
 * loop() rules (they decide how fast a pump command is seen):
 *   - nothing in loop() waits: the sensor is read by a state machine, Serial output is short, the display is
 *     redrawn at most once a second (or immediately after a pump event);
 *   - the ACK is published BEFORE the log lines of a command are printed.
 */
#ifdef ARDUINO

#include <Arduino.h>
#include <WiFi.h>

#include "ack_retry.h"
#include "config.h"
#include "display.h"
#include "mqtt_manager.h"
#include "pump.h"
#include "pump_log.h"
#include "sensor.h"
#include "telemetry.h"
#include "time_manager.h"
#if __has_include("secrets.h")
#include "secrets.h"
#else
#error "Copy include/secrets.example.h to include/secrets.h and fill in your Wi-Fi and MQTT settings."
#endif

#define ACK_BUFFER_SIZE 384

static DisplayState g_state;
static uint32_t g_last_sensor_ms = 0;
static uint32_t g_last_display_ms = 0;
static uint32_t g_last_wifi_attempt_ms = 0;
static uint32_t g_seen_pump_changes = 0;
static bool g_warned_unverified = false;
static bool g_reading = false;            /* a non-blocking sensor read is in progress */
static bool g_early_sensor = false;       /* a pump state change asked for a prompt sensor read + telemetry */
static bool g_force_display = false;

/* longest gap between two loop() iterations = worst-case wait of an incoming MQTT message */
static uint32_t g_prev_loop_ms = 0;
static uint32_t g_gap_max_ms = 0;
static uint32_t g_gap_window_ms = 0;

static const char* on_off(bool on) { return on ? "ON" : "OFF"; }

static bool publish_ack(const char* json) { return mqtt_publish_ack(json); }

static void set_pump_event(const char* text) {
    snprintf(g_state.pump_event, sizeof(g_state.pump_event), "%s", text);
    g_force_display = true;
}

static const char* short_reason(const char* reason) {
    if (reason == NULL) return "?";
    if (strcmp(reason, "time_not_synced") == 0) return "no clock";
    if (strcmp(reason, "invalid_pump_state") == 0) return "bad state";
    return reason;                                          /* "expired" */
}

static void log_mode_banner(void) {
    pump_logf(PUMP_LOG_MODE, "%s MODE", pump_mode_name());
    if (pump_is_simulated()) {
        pump_logf(PUMP_LOG_SIMULATION, "Physical relay output remains disabled (ENABLE_PHYSICAL_PUMP=0)");
    } else {
        pump_logf(PUMP_LOG_MODE, "Relay output on GPIO%d is ENABLED by configuration", PIN_RELAY);
    }
}

static void log_ack_event(const AckEvent* ev) {
    switch (ev->kind) {
        case ACK_EVENT_PUBLISHED:
            pump_logf(PUMP_LOG_ACK, "Published successfully (QoS0, written to socket) | id=%s attempt=%u", ev->command_id, ev->attempt); break;
        case ACK_EVENT_RETRY_SCHEDULED:
            pump_logf(PUMP_LOG_ACK, "Publish FAILED | id=%s attempt=%u, retry in %lu ms", ev->command_id, ev->attempt, (unsigned long)PUMP_ACK_RETRY_INTERVAL_MS); break;
        case ACK_EVENT_RETRY_PUBLISHED:
            pump_logf(PUMP_LOG_ACK, "Published successfully on retry | id=%s attempt=%u", ev->command_id, ev->attempt); break;
        case ACK_EVENT_RETRY_FAILED:
            pump_logf(PUMP_LOG_ACK, "Retry FAILED | id=%s attempt=%u", ev->command_id, ev->attempt); break;
        case ACK_EVENT_GAVE_UP:
            pump_logf(PUMP_LOG_ACK, "Giving up | id=%s after %u attempts (backend re-delivers or times out)", ev->command_id, ev->attempt); break;
        case ACK_EVENT_DROPPED_FULL:
            pump_logf(PUMP_LOG_ACK, "Retry queue full, oldest pending ACK replaced | id=%s", ev->command_id); break;
        default: break;
    }
}

static void on_pump_command(const char* payload, size_t length) {
    const uint32_t t_entry = millis();
    char ack[ACK_BUFFER_SIZE];
    PumpCommandOutcome o;

    const bool have_ack = pump_process_command_ex(payload, length, time_manager_unix(), time_manager_unix_ms(),
                                                  t_entry, ack, sizeof(ack), &o);
    if (!have_ack) {
        pump_logf(PUMP_LOG_REJECTED, "Message ignored, no ack possible (not a pump command for %s) | len=%u t=%lu",
                  DEVICE_ID, (unsigned)length, (unsigned long)t_entry);
        return;
    }

    /* 1. ACK first. Logging happens afterwards so it can never delay the acknowledgement. */
    if (o.kind == PUMP_CMD_DUPLICATE) ack_retry_cancel(o.command_id);
    AckEvent ev;
    ack_retry_submit(o.command_id, ack, millis(), publish_ack, &ev);
    const uint32_t t_ack = millis();

    /* 2. Logs, in lifecycle order. */
    char extra[72] = "";
    if (o.has_one_way) snprintf(extra, sizeof(extra), " one_way~%lldms(ntp)", (long long)o.one_way_ms_estimate);
    else if (o.has_age) snprintf(extra, sizeof(extra), " age~%llds(ntp,1s)", (long long)o.command_age_s);
    pump_logf(PUMP_LOG_RX, "Command received | id=%s state=%s t=%lu%s", o.command_id,
              o.has_desired ? on_off(o.desired_state) : "invalid", (unsigned long)t_entry, extra);
    pump_logf(PUMP_LOG_PROCESS, "Validation completed | parse=%lums validate=%lums",
              (unsigned long)(o.t_parsed_ms - o.t_entry_ms), (unsigned long)(o.t_validated_ms - o.t_parsed_ms));

    if (o.kind == PUMP_CMD_DUPLICATE) {
        pump_logf(PUMP_LOG_REJECTED, "reason=duplicate action=not_executed, cached ACK re-sent | id=%s", o.command_id);
        set_pump_event("DUP ignored");
    } else if (o.kind == PUMP_CMD_ACCEPTED) {
        pump_logf(PUMP_LOG_ACCEPTED, "%s accepted | id=%s", pump_is_simulated() ? "Simulated command" : "Command", o.command_id);
        pump_logf(PUMP_LOG_STATE, "Logical Pump state %s: %s | mode=%s", o.state_changed ? "updated" : "unchanged (already so)",
                  on_off(o.state_after), pump_mode_name());
        if (pump_is_simulated()) pump_logf(PUMP_LOG_SIMULATION, "Physical relay output remains disabled");
        else                     pump_logf(PUMP_LOG_STATE, "Configured operating mode: PHYSICAL (relay driven, no position feedback)");
        char text[DISPLAY_COLUMNS + 1];
        snprintf(text, sizeof(text), "OK %s", on_off(o.state_after));
        set_pump_event(text);
    } else {
        pump_logf(PUMP_LOG_REJECTED, "reason=%s | id=%s", o.reason ? o.reason : "?", o.command_id);
        pump_logf(PUMP_LOG_STATE, "Logical Pump state unchanged: %s (requested %s was NOT applied)", on_off(o.state_after),
                  o.has_desired ? on_off(o.desired_state) : "?");
        char text[DISPLAY_COLUMNS + 1];
        snprintf(text, sizeof(text), "REJ %s", short_reason(o.reason));
        set_pump_event(text);
    }
    log_ack_event(&ev);
    pump_logf(PUMP_LOG_LATENCY, "id=%s processing=%lums ack_publish=%lums total=%lums (millis)", o.command_id,
              (unsigned long)(o.t_done_ms - o.t_entry_ms), (unsigned long)(t_ack - o.t_done_ms),
              (unsigned long)(t_ack - t_entry));

    if (o.state_changed) g_early_sensor = true;               /* tell the backend through telemetry soon */
}

static void maintain_wifi(uint32_t now) {
    if (WiFi.status() == WL_CONNECTED) return;
    if (now - g_last_wifi_attempt_ms < WIFI_RETRY_MS && g_last_wifi_attempt_ms != 0) return;
    g_last_wifi_attempt_ms = now == 0 ? 1 : now;
    Serial.printf("[WIFI] connecting... status=%d\n", WiFi.status());
    WiFi.disconnect();
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
#if WIFI_DISABLE_MODEM_SLEEP
    WiFi.setSleep(false);
#endif
}

static void finish_reading(SensorStatus status, const SensorReadings& readings) {
    g_state.sensor_ok = (status == SENSOR_OK);
    g_state.sensor_error = g_state.sensor_ok ? NULL : sensor_status_name(status);

    if (!g_state.sensor_ok) {
        Serial.printf("[SENSOR] %s: nothing published\n", sensor_status_name(status));
        return;
    }

    g_state.readings = readings;
    g_state.have_readings = true;

    if (!sensor_map_is_verified()) {
        if (!g_warned_unverified) {
            Serial.println("[SENSOR] register map NOT verified (config.h): readings are shown but NOT published.");
            g_warned_unverified = true;
        }
        return;
    }

    const int64_t now = time_manager_unix();
    if (now == 0) {
        Serial.println("[TIME] clock not synchronised yet: nothing published");
        return;
    }

    TelemetryInput input = { DEVICE_ID, now, readings, pump_is_on() };
    char json[MQTT_BUFFER_SIZE];
    size_t length = 0;
    TelemetryStatus built = telemetry_build(&input, json, sizeof(json), &length);
    if (built != TELEMETRY_OK) {
        Serial.printf("[TELEMETRY] not sent: %s\n", telemetry_status_name(built));
        return;
    }

    if (mqtt_publish_telemetry(json)) Serial.printf("[TELEMETRY] %s\n", json);
    else                              Serial.println("[TELEMETRY] MQTT not connected: not sent");
}

void setup() {
    Serial.begin(115200);
    delay(200);
    Serial.println("\nAeroSoil station starting");

    pump_init();
    ack_retry_init();
    log_mode_banner();
    display_begin();
    sensor_begin();

    WiFi.mode(WIFI_STA);
#if WIFI_DISABLE_MODEM_SLEEP
    WiFi.setSleep(false);       /* modem sleep delays packets coming from the broker */
#endif
    time_manager_begin();
    mqtt_begin(on_pump_command);

    g_state.map_verified = sensor_map_is_verified();
    g_state.sensor_ok = true;
    g_prev_loop_ms = g_gap_window_ms = millis();
}

void loop() {
    const uint32_t now = millis();

    /* worst-case MQTT service gap */
    const uint32_t gap = now - g_prev_loop_ms;
    if (gap > g_gap_max_ms) g_gap_max_ms = gap;
    g_prev_loop_ms = now;
    if (now - g_gap_window_ms >= LOOP_GAP_REPORT_MS) {
        Serial.printf("[LOOP] longest gap between loop iterations: %lu ms (last %lu s)\n", (unsigned long)g_gap_max_ms,
                      (unsigned long)(LOOP_GAP_REPORT_MS / 1000));
        g_gap_max_ms = 0;
        g_gap_window_ms = now;
    }

    maintain_wifi(now);
    mqtt_loop(now);

    AckEvent ack_event;
    if (ack_retry_poll(now, mqtt_connected(), publish_ack, &ack_event)) log_ack_event(&ack_event);

    if (pump_tick(millis())) {
        pump_logf(PUMP_LOG_FAILSAFE, "Maximum ON time (%lu ms) reached: simulated state switched OFF", (unsigned long)PUMP_DEVICE_MAX_ON_MS);
        pump_logf(PUMP_LOG_STATE, "Logical Pump state updated: OFF | mode=%s", pump_mode_name());
        if (pump_is_simulated()) pump_logf(PUMP_LOG_SIMULATION, "Physical relay output remains disabled");
        set_pump_event("FAILSAFE OFF");
        g_early_sensor = true;
    }

    /* Non-blocking sensor read: start when due, then advance one step per loop iteration. */
    if (!g_reading) {
        const bool regular = g_last_sensor_ms == 0 || now - g_last_sensor_ms >= SENSOR_INTERVAL_MS;
        const bool early = g_early_sensor && now - g_last_sensor_ms >= STATE_CHANGE_TELEMETRY_MIN_MS;
        if (regular || early) {
            g_last_sensor_ms = now == 0 ? 1 : now;
            g_early_sensor = false;
            g_reading = sensor_poll_start(now);
        }
    }
    if (g_reading) {
        SensorReadings readings;
        const SensorStatus status = sensor_poll(now, &readings);
        if (status != SENSOR_PENDING) {
            g_reading = false;
            finish_reading(status, readings);
        }
    }

    const bool pump_changed = pump_state_changes() != g_seen_pump_changes;
    if (pump_changed || g_force_display || now - g_last_display_ms >= DISPLAY_INTERVAL_MS) {
        g_seen_pump_changes = pump_state_changes();
        g_force_display = false;
        g_last_display_ms = now;
        g_state.page = (uint8_t)((now / DISPLAY_PAGE_MS) & 1);
        g_state.wifi_ok = WiFi.status() == WL_CONNECTED;
        g_state.mqtt_ok = mqtt_connected();
        g_state.time_ok = time_manager_unix() != 0;
        g_state.pump_on = pump_is_on();          /* logical state, re-read at every redraw */
        display_update(&g_state);
    }
}

#endif  /* ARDUINO */
