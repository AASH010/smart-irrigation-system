#include "pump_command.h"

#include <stdlib.h>
#include <string.h>

#include "json_util.h"

typedef struct {
    const char* p;
    const char* end;
} Cursor;

static void skip_ws(Cursor* c) {
    while (c->p < c->end && (*c->p == ' ' || *c->p == '\t' || *c->p == '\r' || *c->p == '\n')) ++c->p;
}

/* Reads a JSON string into out (max_len chars). Supports \" \\ \/ \n \r \t; rejects \u escapes. */
static PumpParseStatus read_string(Cursor* c, char* out, size_t max_len, size_t* written) {
    if (c->p >= c->end || *c->p != '"') return PUMP_PARSE_SYNTAX;
    ++c->p;
    size_t n = 0;
    while (c->p < c->end && *c->p != '"') {
        char ch = *c->p++;
        if (ch == '\\') {
            if (c->p >= c->end) return PUMP_PARSE_SYNTAX;
            char e = *c->p++;
            if (e == 'n') ch = '\n';
            else if (e == 'r') ch = '\r';
            else if (e == 't') ch = '\t';
            else if (e == '"' || e == '\\' || e == '/') ch = e;
            else return PUMP_PARSE_SYNTAX;
        } else if ((unsigned char)ch < 0x20) {
            return PUMP_PARSE_SYNTAX;
        }
        if (out != NULL) {
            if (n >= max_len) return PUMP_PARSE_TOO_LONG;
            out[n] = ch;
        }
        ++n;
    }
    if (c->p >= c->end) return PUMP_PARSE_SYNTAX;   /* unterminated */
    ++c->p;                                          /* closing quote */
    if (out != NULL) out[n] = '\0';
    if (written != NULL) *written = n;
    return PUMP_PARSE_OK;
}

static bool match_literal(Cursor* c, const char* word) {
    size_t n = strlen(word);
    if ((size_t)(c->end - c->p) < n || strncmp(c->p, word, n) != 0) return false;
    c->p += n;
    return true;
}

PumpParseStatus pump_command_parse(const char* json, size_t length, PumpCommand* out) {
    if (out == NULL) return PUMP_PARSE_SYNTAX;
    memset(out, 0, sizeof(*out));
    if (json == NULL || length == 0) return PUMP_PARSE_EMPTY;

    Cursor c = { json, json + length };
    skip_ws(&c);
    if (c.p >= c.end) return PUMP_PARSE_EMPTY;
    if (*c.p != '{') return PUMP_PARSE_SYNTAX;
    ++c.p;
    skip_ws(&c);

    if (c.p < c.end && *c.p == '}') { ++c.p; goto finished; }

    for (;;) {
        skip_ws(&c);
        char key[40];
        PumpParseStatus st = read_string(&c, key, sizeof(key) - 1, NULL);
        if (st == PUMP_PARSE_TOO_LONG) {
            /* An overlong key cannot be one we know: skip it by re-reading without storing. */
            return PUMP_PARSE_TOO_LONG;
        }
        if (st != PUMP_PARSE_OK) return st;

        skip_ws(&c);
        if (c.p >= c.end || *c.p != ':') return PUMP_PARSE_SYNTAX;
        ++c.p;
        skip_ws(&c);
        if (c.p >= c.end) return PUMP_PARSE_SYNTAX;

        const bool is_command_id = strcmp(key, "command_id") == 0;
        const bool is_device_id  = strcmp(key, "device_id") == 0;
        const bool is_source     = strcmp(key, "source") == 0;
        const bool is_pump_state = strcmp(key, "pump_state") == 0;
        const bool is_expires    = strcmp(key, "expires_at") == 0;
        const bool is_issued     = strcmp(key, "issued_at") == 0;
        const bool is_sent_ms    = strcmp(key, "sent_at_ms") == 0;

        if (*c.p == '"') {
            if (is_command_id) {
                st = read_string(&c, out->command_id, PUMP_ID_MAX, NULL);
                if (st != PUMP_PARSE_OK) return st;
                out->has_command_id = true;
            } else if (is_device_id) {
                st = read_string(&c, out->device_id, PUMP_ID_MAX, NULL);
                if (st != PUMP_PARSE_OK) return st;
                out->has_device_id = true;
            } else if (is_source) {
                st = read_string(&c, out->source, PUMP_SOURCE_MAX, NULL);
                if (st == PUMP_PARSE_TOO_LONG) st = PUMP_PARSE_OK;   /* informational only */
                if (st != PUMP_PARSE_OK) return st;
            } else {
                st = read_string(&c, NULL, 0, NULL);
                if (st != PUMP_PARSE_OK) return st;
            }
            if (is_pump_state) { out->has_pump_state = true; out->pump_state_is_bool = false; }
        } else if (*c.p == 't' || *c.p == 'f') {
            bool value = (*c.p == 't');
            if (!match_literal(&c, value ? "true" : "false")) return PUMP_PARSE_SYNTAX;
            if (is_pump_state) { out->has_pump_state = true; out->pump_state_is_bool = true; out->pump_state = value; }
        } else if (*c.p == 'n') {
            if (!match_literal(&c, "null")) return PUMP_PARSE_SYNTAX;
            if (is_pump_state) { out->has_pump_state = true; out->pump_state_is_bool = false; }
        } else if (*c.p == '-' || (*c.p >= '0' && *c.p <= '9')) {
            char token[32];
            size_t n = 0;
            while (c.p < c.end && (strchr("+-.eE", *c.p) != NULL || (*c.p >= '0' && *c.p <= '9'))) {
                if (n >= sizeof(token) - 1) return PUMP_PARSE_SYNTAX;
                token[n++] = *c.p++;
            }
            token[n] = '\0';
            char* tail = NULL;
            double number = strtod(token, &tail);
            if (tail == token || *tail != '\0') return PUMP_PARSE_SYNTAX;
            if (is_expires) { out->has_expires_at = true; out->expires_at = (int64_t)number; }
            if (is_issued)  { out->has_issued_at = true;  out->issued_at = (int64_t)number; }
            if (is_sent_ms) { out->has_sent_at_ms = true; out->sent_at_ms = (int64_t)number; }
            if (is_pump_state) { out->has_pump_state = true; out->pump_state_is_bool = false; }
        } else if (*c.p == '{' || *c.p == '[') {
            return PUMP_PARSE_NOT_FLAT;
        } else {
            return PUMP_PARSE_SYNTAX;
        }

        skip_ws(&c);
        if (c.p >= c.end) return PUMP_PARSE_SYNTAX;
        if (*c.p == ',') { ++c.p; continue; }
        if (*c.p == '}') { ++c.p; break; }
        return PUMP_PARSE_SYNTAX;
    }

finished:
    skip_ws(&c);
    return c.p == c.end ? PUMP_PARSE_OK : PUMP_PARSE_SYNTAX;   /* trailing garbage */
}

size_t pump_build_ack(char* buffer, size_t capacity, const char* command_id, const char* device_id,
                      bool accepted, const char* reason, bool reported_state, int64_t timestamp,
                      const char* operating_mode, uint32_t processing_ms) {
    JsonWriter w;
    jw_init(&w, buffer, capacity);
    jw_raw(&w, "{\"command_id\":");
    jw_string(&w, command_id);
    jw_raw(&w, ",\"device_id\":");
    jw_string(&w, device_id);
    jw_printf(&w, ",\"result\":\"%s\",\"reason\":", accepted ? "accepted" : "rejected");
    if (reason != NULL) jw_string(&w, reason);
    else                jw_raw(&w, "null");
    jw_printf(&w, ",\"reported_state\":%s,\"timestamp\":%lld", reported_state ? "true" : "false",
              (long long)timestamp);
    if (operating_mode != NULL) {
        jw_raw(&w, ",\"operating_mode\":");
        jw_string(&w, operating_mode);
        jw_printf(&w, ",\"processing_ms\":%lu", (unsigned long)processing_ms);
    }
    jw_raw(&w, "}");
    return w.overflow ? 0 : w.len;
}
