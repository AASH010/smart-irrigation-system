#pragma once
/*
 * Pump state, command handling and the device-side failsafe.
 *
 * With ENABLE_PHYSICAL_PUMP = 0 (default) the pump is SIMULATED: commands are validated and
 * acknowledged and the reported state follows them, but no GPIO is driven.
 *
 * Rules:
 *   - OFF is always applied (the safe direction), even if the command is expired or the clock is not synced.
 *   - ON is applied only when the clock is valid and the command has not expired.
 *   - The same command_id is answered with the same acknowledgement and acted on once.
 *   - If the pump stays ON longer than PUMP_DEVICE_MAX_ON_MS (backend lost?), it is switched OFF.
 *
 * Three different things are kept apart on purpose:
 *   logical pump state   pump_is_on()          the software state (also tracked in simulation)
 *   physical output      GPIO PIN_RELAY        driven ONLY when ENABLE_PHYSICAL_PUMP == 1
 *   operating mode       pump_mode_name()      derived from ENABLE_PHYSICAL_PUMP, never stored separately
 */

#include <stddef.h>
#include <stdint.h>

#include "pump_command.h"

void pump_init(void);

/* Pure: "SIMULATION" when the physical output is disabled (0), "PHYSICAL" otherwise. */
const char* pump_mode_label_for(int physical_enabled);
/* The mode of THIS firmware build: pump_mode_label_for(ENABLE_PHYSICAL_PUMP). Used by the display, the logs and the ACK. */
const char* pump_mode_name(void);

/* Pure: the GPIO level that puts the relay in the requested state (1 = HIGH, 0 = LOW). Depends on RELAY_ACTIVE_LEVEL. */
int pump_relay_level(bool pump_on);
bool pump_is_on(void);
bool pump_is_simulated(void);

/*
 * Handles one raw command message. Returns true when an acknowledgement was written to ack_buffer.
 * Returns false when no ack must be sent (not JSON, no command_id, addressed to another device).
 * `now_unix` is 0 when the clock is not synchronised; `now_ms` is millis().
 */
bool pump_process_command(const char* payload, size_t length, int64_t now_unix, uint32_t now_ms,
                          char* ack_buffer, size_t ack_capacity);

/* What happened to one command (for logging, display and latency measurements). */
typedef enum {
    PUMP_CMD_IGNORED = 0,     /* no ack: not JSON / no command_id / addressed to another device */
    PUMP_CMD_ACCEPTED,
    PUMP_CMD_REJECTED,
    PUMP_CMD_DUPLICATE        /* same command_id seen before: NOT executed again, the cached ack is re-sent */
} PumpCommandKind;

typedef struct {
    PumpCommandKind kind;
    char            command_id[PUMP_ID_MAX + 1];
    bool            has_desired;
    bool            desired_state;
    const char*     reason;            /* static string, NULL unless rejected */
    bool            state_before;      /* logical state before / after the command */
    bool            state_after;
    bool            state_changed;
    /* Local elapsed-time stamps (milliseconds, clock = millis() on the ESP32). */
    uint32_t        t_entry_ms;        /* MQTT callback entry (the caller's now_ms) */
    uint32_t        t_parsed_ms;       /* JSON parsed */
    uint32_t        t_validated_ms;    /* accept / reject decided */
    uint32_t        t_applied_ms;      /* logical state (and, in PHYSICAL mode, the output) updated */
    uint32_t        t_done_ms;         /* acknowledgement built */
    /* Backend -> device age, only when the device clock is NTP-synchronised and the command carries issued_at.
     * Resolution is ONE SECOND and includes any clock error: indicative only. */
    bool            has_age;
    int64_t         command_age_s;
    /* Backend publish time -> now, in ms, when the command carries sent_at_ms and the NTP clock is valid.
     * Accuracy is limited by the clock error of the backend host and of the ESP32 (typically tens of ms). */
    bool            has_one_way;
    int64_t         one_way_ms_estimate;
} PumpCommandOutcome;

/* Same as pump_process_command(), additionally filling `outcome` (may be NULL). `now_unix_ms` is the NTP wall clock in
 * milliseconds (0 = not available). */
bool pump_process_command_ex(const char* payload, size_t length, int64_t now_unix, int64_t now_unix_ms,
                             uint32_t now_ms, char* ack_buffer, size_t ack_capacity, PumpCommandOutcome* outcome);

/* Clock used for the stage stamps. Default: millis() on the ESP32, the caller's now_ms on the host. Tests inject their own. */
typedef uint32_t (*PumpClockFn)(void);
void pump_set_clock(PumpClockFn clock);

/* Incremented on every logical state change (command or failsafe): lets loop() redraw the display immediately. */
uint32_t pump_state_changes(void);

/* Call from loop(). Returns true when the failsafe just switched the pump OFF. */
bool pump_tick(uint32_t now_ms);
