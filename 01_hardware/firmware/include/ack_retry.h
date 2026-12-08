#pragma once
/*
 * Application-level delivery of pump acknowledgements.
 *
 * PubSubClient can only publish with QoS 0, and a QoS 0 publish that returns true only means "written to the TCP
 * socket": there is no broker PUBACK. What CAN be known is whether the publish call itself failed (client not
 * connected, buffer too small, socket write error). This module keeps such an ACK and retries it from loop():
 *
 *   - the first attempt is made immediately when the ACK is submitted;
 *   - a failed attempt is retried every PUMP_ACK_RETRY_INTERVAL_MS, at most PUMP_ACK_MAX_ATTEMPTS times in total and
 *     never beyond PUMP_ACK_RETRY_WINDOW_MS after the first attempt, then the ACK is given up (and reported as such);
 *   - the backend closes the loop from its side: it re-delivers a command whose ACK it has not seen, and the device
 *     answers that duplicate with the cached ACK (see pump.cpp), so a lost QoS 0 ACK is recovered as well.
 *
 * Pure logic (the publish function is injected): no Arduino or MQTT dependency.
 */

#include <stddef.h>
#include <stdint.h>

#include "pump_command.h"

#define ACK_RETRY_SLOTS 4
#define ACK_RETRY_JSON_MAX 384

typedef bool (*AckPublishFn)(const char* json);

typedef enum {
    ACK_EVENT_NONE = 0,
    ACK_EVENT_PUBLISHED,          /* handed to the MQTT client on the first attempt */
    ACK_EVENT_RETRY_SCHEDULED,    /* first attempt failed: will be retried */
    ACK_EVENT_RETRY_PUBLISHED,    /* a later attempt succeeded */
    ACK_EVENT_RETRY_FAILED,       /* a later attempt failed again (another one is scheduled) */
    ACK_EVENT_GAVE_UP,            /* attempts or time window exhausted: the ACK is lost */
    ACK_EVENT_DROPPED_FULL        /* no free slot: the oldest pending ACK was replaced */
} AckEventKind;

typedef struct {
    AckEventKind kind;
    char         command_id[PUMP_ID_MAX + 1];
    uint8_t      attempt;         /* number of the attempt this event is about (1-based) */
} AckEvent;

void   ack_retry_init(void);
/* Tries to publish now. Returns true when the publish function accepted it. A failed first attempt is queued. */
bool   ack_retry_submit(const char* command_id, const char* json, uint32_t now_ms, AckPublishFn publish, AckEvent* event);
/* Call from loop(). Makes at most one due attempt. Returns true when `event` was filled. Does nothing while
 * `can_publish` is false (MQTT down): waiting is not counted as an attempt. */
bool   ack_retry_poll(uint32_t now_ms, bool can_publish, AckPublishFn publish, AckEvent* event);
/* The backend re-sent the command and the cached ACK was published again: the pending copy is obsolete. */
void   ack_retry_cancel(const char* command_id);
size_t ack_retry_pending(void);
