#pragma once
/* MQTT connection, publishing telemetry/acks and receiving pump commands. ESP32 only. */

#include <stddef.h>
#include <stdint.h>

typedef void (*MqttCommandHandler)(const char* payload, size_t length);

typedef struct {
    uint32_t connects;          /* successful connections (every one is followed by a fresh SUBSCRIBE) */
    uint32_t disconnects;       /* connection losses noticed by mqtt_loop() */
    uint32_t subscribes_sent;   /* SUBSCRIBE packets written successfully */
    uint32_t subscribes_failed; /* SUBSCRIBE could not be written (the connection is dropped and retried) */
    uint32_t connect_failures;
    int      last_state;        /* PubSubClient state(): 0 = connected, <0 connection problem, >0 refused by the broker */
} MqttStats;

void mqtt_begin(MqttCommandHandler handler);
void mqtt_loop(uint32_t now_ms);          /* call every loop(): reconnects with back-off, re-subscribes, never blocks long */
bool mqtt_connected(void);
/* True after a successful SUBSCRIBE write on the CURRENT connection. PubSubClient does not read the broker's SUBACK,
 * so this means "SUBSCRIBE sent", not "broker confirmed". */
bool mqtt_subscribed(void);
const MqttStats* mqtt_stats(void);
bool mqtt_publish_telemetry(const char* json);
/* QoS 0 (PubSubClient limitation). true = written to the socket; delivery is NOT confirmed by the broker. */
bool mqtt_publish_ack(const char* json);
