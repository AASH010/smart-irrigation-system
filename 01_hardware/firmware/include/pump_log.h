#pragma once
/*
 * Pump logging: one consistent "[PUMP][TAG] message" format, optionally coloured with ANSI escape sequences.
 *
 * - Every pump line starts with the permanent, searchable prefix "[PUMP]".
 * - Colours are applied to [PUMP] lines ONLY and are always reset at the end of the line.
 * - Colours are switched by PUMP_LOG_COLOR (config.h) and can be changed at run time with pump_log_set_color().
 * - The operating mode is never typed into a message by hand: callers pass pump_mode_name(), which is derived from
 *   ENABLE_PHYSICAL_PUMP.
 *
 * Colour scheme (ANSI SGR):
 *   RX cyan | ACCEPTED green | STATE bright green | ACK magenta | REJECTED red | FAILSAFE yellow
 *   MODE bright blue | SIMULATION magenta | PROCESS grey | LATENCY bright cyan
 */

#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>

typedef enum {
    PUMP_LOG_MODE = 0,
    PUMP_LOG_SIMULATION,
    PUMP_LOG_RX,
    PUMP_LOG_PROCESS,
    PUMP_LOG_ACCEPTED,
    PUMP_LOG_REJECTED,
    PUMP_LOG_STATE,
    PUMP_LOG_ACK,
    PUMP_LOG_FAILSAFE,
    PUMP_LOG_LATENCY,
    PUMP_LOG_TAG_COUNT
} PumpLogTag;

#define PUMP_ANSI_RESET "\x1b[0m"

const char* pump_log_tag_name(PumpLogTag tag);      /* "RX", "ACK", ... */
const char* pump_log_color_code(PumpLogTag tag);    /* "\x1b[36m", ... */

/* Pure. Writes "[PUMP][TAG] text" (without newline); with `color` the line is wrapped in the tag's colour code and
 * the reset sequence. Always NUL-terminated, truncated (never overflows). Returns the length written. */
size_t pump_log_vformat(char* out, size_t capacity, PumpLogTag tag, bool color, const char* fmt, va_list args);
size_t pump_log_format(char* out, size_t capacity, PumpLogTag tag, bool color, const char* fmt, ...)
#if defined(__GNUC__)
    __attribute__((format(printf, 5, 6)))
#endif
    ;

/* Output. The default sink is Serial on the ESP32 (stdout on the host). A sink receives one complete line,
 * including the trailing "\n". */
typedef void (*PumpLogSink)(const char* line, size_t length);
void pump_log_set_sink(PumpLogSink sink);           /* NULL restores the default */
void pump_log_set_color(bool enabled);
bool pump_log_color_enabled(void);                  /* defaults to PUMP_LOG_COLOR */

void pump_logf(PumpLogTag tag, const char* fmt, ...)
#if defined(__GNUC__)
    __attribute__((format(printf, 2, 3)))
#endif
    ;
