#pragma once
/* Tiny bounded JSON writer (no heap, no external library). */

#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <stddef.h>

typedef struct {
    char*  buf;
    size_t cap;
    size_t len;
    bool   overflow;
} JsonWriter;

static inline void jw_init(JsonWriter* w, char* buf, size_t cap) {
    w->buf = buf; w->cap = cap; w->len = 0; w->overflow = false;
    if (cap > 0) buf[0] = '\0';
}

static inline void jw_raw(JsonWriter* w, const char* text) {
    size_t n = strlen(text);
    if (w->overflow || w->len + n + 1 > w->cap) { w->overflow = true; return; }
    memcpy(w->buf + w->len, text, n + 1);
    w->len += n;
}

static inline void jw_printf(JsonWriter* w, const char* fmt, ...) {
    if (w->overflow) return;
    va_list args;
    va_start(args, fmt);
    int n = vsnprintf(w->buf + w->len, w->cap - w->len, fmt, args);
    va_end(args);
    if (n < 0 || (size_t)n >= w->cap - w->len) { w->overflow = true; return; }
    w->len += (size_t)n;
}

/* Writes "text" with the quotes and the escaping JSON requires. */
static inline void jw_string(JsonWriter* w, const char* text) {
    jw_raw(w, "\"");
    for (const char* p = text; *p && !w->overflow; ++p) {
        unsigned char c = (unsigned char)*p;
        if (c == '"')       jw_raw(w, "\\\"");
        else if (c == '\\') jw_raw(w, "\\\\");
        else if (c == '\n') jw_raw(w, "\\n");
        else if (c == '\r') jw_raw(w, "\\r");
        else if (c == '\t') jw_raw(w, "\\t");
        else if (c < 0x20)  jw_printf(w, "\\u%04x", c);
        else { char one[2] = { (char)c, '\0' }; jw_raw(w, one); }
    }
    jw_raw(w, "\"");
}
