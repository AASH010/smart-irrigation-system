#include "pump.h"

#include <string.h>

#include "config.h"
#include "pump_command.h"
#include "time_manager.h"

#define ACK_CACHE_SIZE 8
#define ACK_MAX_LENGTH 384

static bool     g_on = false;
static uint32_t g_on_since_ms = 0;
static uint32_t g_state_changes = 0;
static PumpClockFn g_clock = NULL;

static struct {
    char id[PUMP_ID_MAX + 1];
    char ack[ACK_MAX_LENGTH];
    bool used;
} g_cache[ACK_CACHE_SIZE];
static size_t g_cache_next = 0;

#ifdef ARDUINO
#include <Arduino.h>
#endif

int pump_relay_level(bool pump_on) {
    return (pump_on == (RELAY_ACTIVE_LEVEL != 0)) ? 1 : 0;
}

const char* pump_mode_label_for(int physical_enabled) {
    return physical_enabled ? "PHYSICAL" : "SIMULATION";
}

const char* pump_mode_name(void) { return pump_mode_label_for(ENABLE_PHYSICAL_PUMP); }

void pump_set_clock(PumpClockFn clock) { g_clock = clock; }

static uint32_t stamp(uint32_t fallback_ms) {
    if (g_clock != NULL) return g_clock();
#ifdef ARDUINO
    (void)fallback_ms;
    return (uint32_t)millis();
#else
    return fallback_ms;
#endif
}

/* The ONLY place that can touch the relay GPIO, and only when ENABLE_PHYSICAL_PUMP == 1 on the ESP32. */
static void drive_hardware(bool on) {
#if defined(ARDUINO) && ENABLE_PHYSICAL_PUMP
    digitalWrite(PIN_RELAY, pump_relay_level(on) ? HIGH : LOW);
#else
    (void)on;   /* simulated pump: nothing to drive */
#endif
}

static void set_pump(bool on, uint32_t now_ms) {
    if (on && !g_on) g_on_since_ms = now_ms;
    if (on != g_on) ++g_state_changes;
    g_on = on;
    drive_hardware(on);
}

void pump_init(void) {
    g_on = false;
    g_on_since_ms = 0;
    g_state_changes = 0;
    g_cache_next = 0;
    memset(g_cache, 0, sizeof(g_cache));
#if defined(ARDUINO) && ENABLE_PHYSICAL_PUMP
    /* Set the OFF level BEFORE making the pin an output: an active-HIGH relay must never see a HIGH glitch at boot. */
    digitalWrite(PIN_RELAY, pump_relay_level(false) ? HIGH : LOW);
    pinMode(PIN_RELAY, OUTPUT);
#endif
    drive_hardware(false);   /* always start OFF */
}

bool pump_is_on(void) { return g_on; }

bool pump_is_simulated(void) { return ENABLE_PHYSICAL_PUMP == 0; }

uint32_t pump_state_changes(void) { return g_state_changes; }

static const char* cached_ack(const char* command_id) {
    for (size_t i = 0; i < ACK_CACHE_SIZE; ++i) {
        if (g_cache[i].used && strcmp(g_cache[i].id, command_id) == 0) return g_cache[i].ack;
    }
    return NULL;
}

static void remember(const char* command_id, const char* ack) {
    strncpy(g_cache[g_cache_next].id, command_id, PUMP_ID_MAX);
    g_cache[g_cache_next].id[PUMP_ID_MAX] = '\0';
    strncpy(g_cache[g_cache_next].ack, ack, ACK_MAX_LENGTH - 1);
    g_cache[g_cache_next].ack[ACK_MAX_LENGTH - 1] = '\0';
    g_cache[g_cache_next].used = true;
    g_cache_next = (g_cache_next + 1) % ACK_CACHE_SIZE;
}

bool pump_process_command_ex(const char* payload, size_t length, int64_t now_unix, int64_t now_unix_ms,
                             uint32_t now_ms, char* ack_buffer, size_t ack_capacity, PumpCommandOutcome* outcome) {
    PumpCommandOutcome local;
    PumpCommandOutcome* o = outcome != NULL ? outcome : &local;
    memset(o, 0, sizeof(*o));
    o->kind = PUMP_CMD_IGNORED;
    o->state_before = o->state_after = g_on;
    o->t_entry_ms = now_ms;

    PumpCommand cmd;
    if (pump_command_parse(payload, length, &cmd) != PUMP_PARSE_OK) return false;
    o->t_parsed_ms = stamp(now_ms);
    if (!cmd.has_command_id || cmd.command_id[0] == '\0') return false;
    if (cmd.has_device_id && strcmp(cmd.device_id, DEVICE_ID) != 0) return false;   /* not for us */

    strncpy(o->command_id, cmd.command_id, PUMP_ID_MAX);
    o->command_id[PUMP_ID_MAX] = '\0';
    o->has_desired = cmd.has_pump_state && cmd.pump_state_is_bool;
    o->desired_state = o->has_desired && cmd.pump_state;
    if (cmd.has_issued_at && time_is_valid(now_unix)) { o->has_age = true; o->command_age_s = now_unix - cmd.issued_at; }
    if (cmd.has_sent_at_ms && now_unix_ms > 0 && time_is_valid(now_unix)) {
        o->has_one_way = true;
        o->one_way_ms_estimate = now_unix_ms - cmd.sent_at_ms;
    }

    const char* previous = cached_ack(cmd.command_id);
    if (previous != NULL) {                                  /* duplicate delivery: answer, do not act */
        size_t n = strlen(previous);
        if (n + 1 > ack_capacity) return false;
        memcpy(ack_buffer, previous, n + 1);
        o->kind = PUMP_CMD_DUPLICATE;
        o->t_validated_ms = o->t_applied_ms = o->t_done_ms = stamp(now_ms);
        return true;
    }

    bool accepted = true;
    const char* reason = NULL;

    if (!cmd.has_pump_state || !cmd.pump_state_is_bool) {
        accepted = false;
        reason = "invalid_pump_state";
    } else if (cmd.pump_state) {                             /* ON needs a trustworthy clock and a live command */
        if (!time_is_valid(now_unix)) {
            accepted = false;
            reason = "time_not_synced";
        } else if (cmd.has_expires_at && cmd.expires_at < now_unix) {
            accepted = false;
            reason = "expired";
        }
    }
    o->t_validated_ms = stamp(now_ms);

    if (accepted) {
        set_pump(cmd.pump_state, now_ms);                    /* ON when validated; OFF is always applied */
    }
    o->t_applied_ms = stamp(now_ms);

    o->state_after = g_on;
    o->state_changed = (o->state_after != o->state_before);
    o->kind = accepted ? PUMP_CMD_ACCEPTED : PUMP_CMD_REJECTED;
    o->reason = reason;

    const uint32_t built = stamp(now_ms);
    size_t n = pump_build_ack(ack_buffer, ack_capacity, cmd.command_id, DEVICE_ID, accepted, reason,
                              g_on, time_is_valid(now_unix) ? now_unix : 0,
                              pump_mode_name(), (uint32_t)(built - now_ms));
    if (n == 0) return false;
    o->t_done_ms = built;
    remember(cmd.command_id, ack_buffer);
    return true;
}

bool pump_process_command(const char* payload, size_t length, int64_t now_unix, uint32_t now_ms,
                          char* ack_buffer, size_t ack_capacity) {
    return pump_process_command_ex(payload, length, now_unix, 0, now_ms, ack_buffer, ack_capacity, NULL);
}

bool pump_tick(uint32_t now_ms) {
    if (g_on && (uint32_t)(now_ms - g_on_since_ms) >= PUMP_DEVICE_MAX_ON_MS) {
        set_pump(false, now_ms);
        return true;
    }
    return false;
}
