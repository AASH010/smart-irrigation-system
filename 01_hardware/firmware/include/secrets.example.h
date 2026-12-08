#pragma once
/*
 * Copy this file to include/secrets.h and fill in your values.
 * include/secrets.h is ignored by git: NEVER commit real credentials.
 *
 * A public broker on port 1883 (for example broker.hivemq.com) is for throw-away tests only:
 * the connection is unencrypted and anyone can read the topics and publish pump commands.
 * Use your own authenticated broker for anything real.
 */

#define WIFI_SSID     "your-wifi-name"
#define WIFI_PASSWORD "your-wifi-password"

#define MQTT_HOST     "192.168.1.10"   /* your broker's address */
#define MQTT_PORT     1883
#define MQTT_USERNAME ""               /* leave empty if the broker has no authentication */
#define MQTT_PASSWORD ""
#define MQTT_CLIENT_ID "aerosoil-esp32-station-01"
