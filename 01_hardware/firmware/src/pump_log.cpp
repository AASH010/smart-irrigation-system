#include "pump_log.h"

#include <stdio.h>
#include <string.h>

#include "config.h"

#define PUMP_LOG_LINE_MAX 200

static bool        g_color = (PUMP_LOG_COLOR != 0);
static PumpLogSink g_sink = NULL;

static const struct {
    const char* name;
    const char* color;
} k_tags[PUMP_LOG_TAG_COUNT] = {
    /* PUMP_LOG_MODE       */ { "MODE",       "\x1b[94m" },   /* bright blue    */
    /* PUMP_LOG_SIMULATION */ { "SIMULATION", "\x1b[35m" },   /* magenta        */
    /* PUMP_LOG_RX         */ { "RX",         "\x1b[36m" },   /* cyan           */
    /* PUMP_LOG_PROCESS    */ { "PROCESS",    "\x1b[90m" },   /* grey           */
    /* PUMP_LOG_ACCEPTED   */ { "ACCEPTED",   "\x1b[32m" },   /* green          */
    /* PUMP_LOG_REJECTED   */ { "REJECTED",   "\x1b[31m" },   /* red            */
    /* PUMP_LOG_STATE      */ { "STATE",      "\x1b[92m" },   /* bright green   */
    /* PUMP_LOG_ACK        */ { "ACK",        "\x1b[35m" },   /* magenta        */
    /* PUMP_LOG_FAILSAFE   */ { "FAILSAFE",   "\x1b[33m" },   /* yellow         */
    /* PUMP_LOG_LATENCY    */ { "LATENCY",    "\x1b[96m" },   /* bright cyan    */
};

const char* pump_log_tag_name(PumpLogTag tag) {
    return (unsigned)tag < PUMP_LOG_TAG_COUNT ? k_tags[tag].name : "?";
}

const char* pump_log_color_code(PumpLogTag tag) {
    return (unsigned)tag < PUMP_LOG_TAG_COUNT ? k_tags[tag].color : "";
}

size_t pump_log_vformat(char* out, size_t capacity, PumpLogTag tag, bool color, const char* fmt, va_list args) {
    if (out == NULL || capacity == 0) return 0;
    out[0] = '\0';

    const size_t reset_len = strlen(PUMP_ANSI_RESET);
    const char*  prefix_color = color ? pump_log_color_code(tag) : "";
    const size_t reserve = color ? reset_len : 0;          /* the reset must always fit */

    size_t len = 0;
    int n = snprintf(out, capacity, "%s[PUMP][%s] ", prefix_color, pump_log_tag_name(tag));
    if (n < 0) { out[0] = '\0'; return 0; }
    len = (size_t)n >= capacity ? capacity - 1 : (size_t)n;

    if (len + reserve < capacity) {
        int m = vsnprintf(out + len, capacity - len - reserve, fmt, args);
        if (m > 0) {
            size_t room = capacity - len - reserve - 1;     /* characters vsnprintf could keep */
            len += (size_t)m > room ? room : (size_t)m;
        }
    }
    if (color && len + reset_len < capacity) {
        memcpy(out + len, PUMP_ANSI_RESET, reset_len + 1);
        len += reset_len;
    }
    out[len] = '\0';
    return len;
}

size_t pump_log_format(char* out, size_t capacity, PumpLogTag tag, bool color, const char* fmt, ...) {
    va_list args;
    va_start(args, fmt);
    size_t n = pump_log_vformat(out, capacity, tag, color, fmt, args);
    va_end(args);
    return n;
}

void pump_log_set_sink(PumpLogSink sink) { g_sink = sink; }
void pump_log_set_color(bool enabled) { g_color = enabled; }
bool pump_log_color_enabled(void) { return g_color; }

#ifdef ARDUINO
#include <Arduino.h>
static void default_sink(const char* line, size_t length) { Serial.write((const uint8_t*)line, length); }
#else
static void default_sink(const char* line, size_t length) { fwrite(line, 1, length, stdout); }
#endif

void pump_logf(PumpLogTag tag, const char* fmt, ...) {
    char line[PUMP_LOG_LINE_MAX];
    va_list args;
    va_start(args, fmt);
    size_t n = pump_log_vformat(line, sizeof(line) - 1, tag, g_color, fmt, args);
    va_end(args);
    line[n++] = '\n';                                       /* room was kept for it (sizeof - 1) */
    line[n] = '\0';
    (g_sink != NULL ? g_sink : default_sink)(line, n);
}
