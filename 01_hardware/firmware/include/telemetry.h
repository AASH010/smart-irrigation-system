#pragma once
/* Builds the telemetry JSON message exactly as schemas/telemetry.schema.json (v2) defines it. */

#include <stddef.h>
#include <stdint.h>

#include "sensor.h"

typedef struct {
    const char*    device_id;
    int64_t        timestamp;    /* Unix seconds (UTC) from NTP */
    SensorReadings sensors;
    bool           pump_state;
} TelemetryInput;

typedef enum {
    TELEMETRY_OK = 0,
    TELEMETRY_BAD_DEVICE_ID,
    TELEMETRY_BAD_TIMESTAMP,
    TELEMETRY_MOISTURE_RANGE,
    TELEMETRY_TEMPERATURE_RANGE,
    TELEMETRY_PH_RANGE,
    TELEMETRY_EC_RANGE,
    TELEMETRY_NPK_RANGE,
    TELEMETRY_BUFFER_TOO_SMALL
} TelemetryStatus;

/* Same limits as the backend schema: a message the backend would reject is never produced. */
TelemetryStatus telemetry_validate(const TelemetryInput* input);

/* Writes the JSON into `buffer`; `length` receives the number of characters. */
TelemetryStatus telemetry_build(const TelemetryInput* input, char* buffer, size_t capacity, size_t* length);

const char* telemetry_status_name(TelemetryStatus status);
