#pragma once
/*
 * Pump command parsing (backend -> device) and acknowledgement building (device -> backend).
 *
 *   command  {"schema":1,"command_id":"..","device_id":"..","pump_state":true,
 *             "issued_at":N,"expires_at":N,"source":"AUTO","sent_at_ms":N}
 *   ack      {"command_id":"..","device_id":"..","result":"accepted"|"rejected",
 *             "reason":null|"..","reported_state":true|false,"timestamp":N,
 *             "operating_mode":"SIMULATION"|"PHYSICAL","processing_ms":N}
 *
 * "sent_at_ms" (backend wall clock, ms) and the two trailing ack fields are optional additions: an older backend /
 * firmware simply ignores them.
 *
 * The parser accepts only a FLAT JSON object (no nesting) and rejects anything else.
 */

#include <stddef.h>
#include <stdint.h>

#define PUMP_ID_MAX     63
#define PUMP_SOURCE_MAX 15

typedef enum {
    PUMP_PARSE_OK = 0,
    PUMP_PARSE_EMPTY,
    PUMP_PARSE_SYNTAX,
    PUMP_PARSE_NOT_FLAT,
    PUMP_PARSE_TOO_LONG
} PumpParseStatus;

typedef struct {
    char    command_id[PUMP_ID_MAX + 1];
    char    device_id[PUMP_ID_MAX + 1];
    char    source[PUMP_SOURCE_MAX + 1];
    bool    has_command_id;
    bool    has_device_id;
    bool    has_pump_state;     /* the key is present */
    bool    pump_state_is_bool; /* ...and it is true/false */
    bool    pump_state;
    bool    has_expires_at;
    int64_t expires_at;
    bool    has_issued_at;
    int64_t issued_at;          /* Unix seconds, backend clock */
    bool    has_sent_at_ms;
    int64_t sent_at_ms;         /* Unix milliseconds, backend clock, taken just before publishing */
} PumpCommand;

PumpParseStatus pump_command_parse(const char* json, size_t length, PumpCommand* out);

/* Writes the acknowledgement JSON. Returns its length, or 0 if the buffer is too small.
 * `operating_mode` / `processing_ms` are the optional trailing fields (mode NULL -> both omitted). */
size_t pump_build_ack(char* buffer, size_t capacity, const char* command_id, const char* device_id,
                      bool accepted, const char* reason /* NULL -> null */, bool reported_state,
                      int64_t timestamp, const char* operating_mode, uint32_t processing_ms);
