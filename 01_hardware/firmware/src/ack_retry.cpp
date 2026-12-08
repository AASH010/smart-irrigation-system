#include "ack_retry.h"

#include <string.h>

#include "config.h"

typedef struct {
    bool     used;
    char     id[PUMP_ID_MAX + 1];
    char     json[ACK_RETRY_JSON_MAX];
    uint8_t  attempts;            /* attempts already made */
    uint32_t first_ms;
    uint32_t next_ms;
} Slot;

static Slot g_slots[ACK_RETRY_SLOTS];

static bool due(uint32_t now_ms, uint32_t when_ms) { return (int32_t)(now_ms - when_ms) >= 0; }

static void fill(AckEvent* e, AckEventKind kind, const char* id, uint8_t attempt) {
    if (e == NULL) return;
    e->kind = kind;
    strncpy(e->command_id, id, PUMP_ID_MAX);
    e->command_id[PUMP_ID_MAX] = '\0';
    e->attempt = attempt;
}

void ack_retry_init(void) { memset(g_slots, 0, sizeof(g_slots)); }

size_t ack_retry_pending(void) {
    size_t n = 0;
    for (size_t i = 0; i < ACK_RETRY_SLOTS; ++i) if (g_slots[i].used) ++n;
    return n;
}

void ack_retry_cancel(const char* command_id) {
    for (size_t i = 0; i < ACK_RETRY_SLOTS; ++i) {
        if (g_slots[i].used && strcmp(g_slots[i].id, command_id) == 0) g_slots[i].used = false;
    }
}

bool ack_retry_submit(const char* command_id, const char* json, uint32_t now_ms, AckPublishFn publish, AckEvent* event) {
    if (event != NULL) event->kind = ACK_EVENT_NONE;
    if (command_id == NULL || json == NULL || publish == NULL || strlen(json) + 1 > ACK_RETRY_JSON_MAX) return false;

    ack_retry_cancel(command_id);                 /* a newer copy of the same ACK replaces the pending one */
    if (publish(json)) {
        fill(event, ACK_EVENT_PUBLISHED, command_id, 1);
        return true;
    }

    size_t slot = ACK_RETRY_SLOTS;
    for (size_t i = 0; i < ACK_RETRY_SLOTS; ++i) if (!g_slots[i].used) { slot = i; break; }
    bool replaced = false;
    if (slot == ACK_RETRY_SLOTS) {                /* full: replace the oldest */
        slot = 0;
        for (size_t i = 1; i < ACK_RETRY_SLOTS; ++i) if ((int32_t)(g_slots[slot].first_ms - g_slots[i].first_ms) > 0) slot = i;
        replaced = true;
    }
    g_slots[slot].used = true;
    strncpy(g_slots[slot].id, command_id, PUMP_ID_MAX);
    g_slots[slot].id[PUMP_ID_MAX] = '\0';
    strncpy(g_slots[slot].json, json, ACK_RETRY_JSON_MAX - 1);
    g_slots[slot].json[ACK_RETRY_JSON_MAX - 1] = '\0';
    g_slots[slot].attempts = 1;
    g_slots[slot].first_ms = now_ms;
    g_slots[slot].next_ms = now_ms + PUMP_ACK_RETRY_INTERVAL_MS;
    fill(event, replaced ? ACK_EVENT_DROPPED_FULL : ACK_EVENT_RETRY_SCHEDULED, command_id, 1);
    return false;
}

bool ack_retry_poll(uint32_t now_ms, bool can_publish, AckPublishFn publish, AckEvent* event) {
    if (event != NULL) event->kind = ACK_EVENT_NONE;
    if (publish == NULL) return false;

    for (size_t i = 0; i < ACK_RETRY_SLOTS; ++i) {
        Slot* s = &g_slots[i];
        if (!s->used) continue;

        const bool window_over = (uint32_t)(now_ms - s->first_ms) > PUMP_ACK_RETRY_WINDOW_MS;
        if (s->attempts >= PUMP_ACK_MAX_ATTEMPTS || window_over) {
            fill(event, ACK_EVENT_GAVE_UP, s->id, s->attempts);
            s->used = false;
            return true;
        }
        if (!can_publish || !due(now_ms, s->next_ms)) continue;

        ++s->attempts;
        s->next_ms = now_ms + PUMP_ACK_RETRY_INTERVAL_MS;
        if (publish(s->json)) {
            fill(event, ACK_EVENT_RETRY_PUBLISHED, s->id, s->attempts);
            s->used = false;
        } else {
            fill(event, ACK_EVENT_RETRY_FAILED, s->id, s->attempts);
        }
        return true;
    }
    return false;
}
