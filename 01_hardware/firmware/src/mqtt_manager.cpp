#ifdef ARDUINO

#include "mqtt_manager.h"

#include <Arduino.h>
#include <PubSubClient.h>
#include <WiFi.h>

#include "config.h"
#if __has_include("secrets.h")
#include "secrets.h"
#else
#error "Copy include/secrets.example.h to include/secrets.h and fill in your Wi-Fi and MQTT settings."
#endif

static WiFiClient g_wifi;
static PubSubClient g_mqtt(g_wifi);
static MqttCommandHandler g_handler = NULL;
static uint32_t g_next_attempt_ms = 0;
static uint32_t g_backoff_ms = MQTT_RETRY_MIN_MS;
static bool g_was_connected = false;
static bool g_subscribed = false;
static MqttStats g_stats = {0, 0, 0, 0, 0, 0};

static void on_message(char* topic, uint8_t* payload, unsigned int length) {
    if (g_handler != NULL && strcmp(topic, TOPIC_PUMP_COMMAND) == 0) {
        g_handler((const char*)payload, (size_t)length);
    }
}

void mqtt_begin(MqttCommandHandler handler) {
    g_handler = handler;
    g_mqtt.setServer(MQTT_HOST, MQTT_PORT);
    g_mqtt.setBufferSize(MQTT_BUFFER_SIZE);
    g_mqtt.setKeepAlive(MQTT_KEEPALIVE_S);
    g_mqtt.setSocketTimeout(MQTT_SOCKET_TIMEOUT_S);   /* default 15 s would freeze loop() (and the pump failsafe) */
    g_mqtt.setCallback(on_message);
}

bool mqtt_connected(void) { return g_mqtt.connected(); }
bool mqtt_subscribed(void) { return g_subscribed && g_mqtt.connected(); }
const MqttStats* mqtt_stats(void) { return &g_stats; }

static void note_disconnect(void) {
    g_was_connected = false;
    g_subscribed = false;
    ++g_stats.disconnects;
    g_stats.last_state = g_mqtt.state();
    Serial.printf("[MQTT] disconnected (state %d), reconnecting\n", g_stats.last_state);
}

void mqtt_loop(uint32_t now_ms) {
    if (g_mqtt.connected()) {
        g_was_connected = true;
        g_mqtt.loop();
        if (!g_mqtt.connected()) note_disconnect();      /* loop() drops the link on keep-alive / read errors */
        return;
    }
    if (g_was_connected) note_disconnect();
    if (WiFi.status() != WL_CONNECTED) return;                 /* nothing to connect over yet */
    if ((int32_t)(now_ms - g_next_attempt_ms) < 0) return;     /* still backing off */

    const bool has_credentials = MQTT_USERNAME[0] != '\0';
    const bool ok = has_credentials
        ? g_mqtt.connect(MQTT_CLIENT_ID, MQTT_USERNAME, MQTT_PASSWORD)
        : g_mqtt.connect(MQTT_CLIENT_ID);
    g_stats.last_state = g_mqtt.state();

    if (!ok) {
        ++g_stats.connect_failures;
        g_next_attempt_ms = now_ms + g_backoff_ms;
        g_backoff_ms = g_backoff_ms * 2 > MQTT_RETRY_MAX_MS ? MQTT_RETRY_MAX_MS : g_backoff_ms * 2;
        Serial.printf("[MQTT] connect failed (state %d), retry in %lu ms\n", g_stats.last_state,
                      (unsigned long)(g_next_attempt_ms - now_ms));
        return;
    }

    ++g_stats.connects;
    g_was_connected = true;
    g_backoff_ms = MQTT_RETRY_MIN_MS;

    /* A clean session keeps no subscriptions: SUBSCRIBE must be sent after EVERY (re)connection. */
    if (g_mqtt.subscribe(TOPIC_PUMP_COMMAND, 1)) {
        g_subscribed = true;
        ++g_stats.subscribes_sent;
        Serial.printf("[MQTT] connected to %s:%d as %s | SUBSCRIBE %s qos=1 sent (connection #%lu; SUBACK not observable)\n",
                      MQTT_HOST, (int)MQTT_PORT, MQTT_CLIENT_ID, TOPIC_PUMP_COMMAND, (unsigned long)g_stats.connects);
    } else {
        ++g_stats.subscribes_failed;
        Serial.printf("[MQTT] connected but SUBSCRIBE %s FAILED: dropping the connection to retry\n", TOPIC_PUMP_COMMAND);
        g_mqtt.disconnect();
        g_was_connected = false;
        g_next_attempt_ms = now_ms + g_backoff_ms;
    }
}

bool mqtt_publish_telemetry(const char* json) {
    return g_mqtt.connected() && g_mqtt.publish(TOPIC_TELEMETRY, json);
}

/* PubSubClient publishes with QoS 0: a return value of true means the packet was written to the socket, nothing more.
 * Failed publishes are retried by ack_retry.cpp; a lost QoS 0 packet is recovered by the backend re-delivering the command. */
bool mqtt_publish_ack(const char* json) {
    return g_mqtt.connected() && g_mqtt.publish(TOPIC_PUMP_ACK, json);
}

#endif  /* ARDUINO */
