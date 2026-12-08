#include "telemetry.h"

#include <string.h>

#include "config.h"
#include "json_util.h"
#include "time_manager.h"

static bool within(float value, float low, float high) {
    return value >= low && value <= high;   /* false for NaN */
}

TelemetryStatus telemetry_validate(const TelemetryInput* in) {
    if (in == NULL || in->device_id == NULL || in->device_id[0] == '\0') return TELEMETRY_BAD_DEVICE_ID;
    if (!time_is_valid(in->timestamp)) return TELEMETRY_BAD_TIMESTAMP;

    const SensorReadings* s = &in->sensors;
    if (!within(s->moisture_pct, LIMIT_MOISTURE_MIN, LIMIT_MOISTURE_MAX)) return TELEMETRY_MOISTURE_RANGE;
    if (!within(s->temperature_c, LIMIT_TEMPERATURE_MIN, LIMIT_TEMPERATURE_MAX)) return TELEMETRY_TEMPERATURE_RANGE;
    if (!within(s->ph, LIMIT_PH_MIN, LIMIT_PH_MAX)) return TELEMETRY_PH_RANGE;
    if (s->has_ec && s->ec_us_cm > LIMIT_EC_MAX) return TELEMETRY_EC_RANGE;
    if ((s->has_n && s->nitrogen_mg_kg > LIMIT_NPK_MAX) ||
        (s->has_p && s->phosphorus_mg_kg > LIMIT_NPK_MAX) ||
        (s->has_k && s->potassium_mg_kg > LIMIT_NPK_MAX)) return TELEMETRY_NPK_RANGE;
    return TELEMETRY_OK;
}

static void write_optional_uint(JsonWriter* w, bool present, uint16_t value) {
    if (present) jw_printf(w, "%u", (unsigned)value);
    else         jw_raw(w, "null");          /* "not available" is null, never zero */
}

TelemetryStatus telemetry_build(const TelemetryInput* in, char* buffer, size_t capacity, size_t* length) {
    TelemetryStatus status = telemetry_validate(in);
    if (status != TELEMETRY_OK) return status;

    const SensorReadings* s = &in->sensors;
    JsonWriter w;
    jw_init(&w, buffer, capacity);

    jw_printf(&w, "{\"schema_version\":%d,\"device_id\":", SCHEMA_VERSION);
    jw_string(&w, in->device_id);
    jw_printf(&w, ",\"timestamp\":%lld,", (long long)in->timestamp);

    jw_printf(&w, "\"sensors\":{\"soil_moisture_pct\":%.1f,\"soil_temperature_c\":%.1f,\"soil_ec_us_cm\":",
              (double)s->moisture_pct, (double)s->temperature_c);
    write_optional_uint(&w, s->has_ec, s->ec_us_cm);
    jw_printf(&w, ",\"soil_ph\":%.1f,\"nitrogen_mg_kg\":", (double)s->ph);
    write_optional_uint(&w, s->has_n, s->nitrogen_mg_kg);
    jw_raw(&w, ",\"phosphorus_mg_kg\":");
    write_optional_uint(&w, s->has_p, s->phosphorus_mg_kg);
    jw_raw(&w, ",\"potassium_mg_kg\":");
    write_optional_uint(&w, s->has_k, s->potassium_mg_kg);

    jw_printf(&w, "},\"actuators\":{\"pump_state\":%s}}", in->pump_state ? "true" : "false");

    if (w.overflow) return TELEMETRY_BUFFER_TOO_SMALL;
    if (length != NULL) *length = w.len;
    return TELEMETRY_OK;
}

const char* telemetry_status_name(TelemetryStatus status) {
    switch (status) {
        case TELEMETRY_OK:                 return "ok";
        case TELEMETRY_BAD_DEVICE_ID:      return "bad device id";
        case TELEMETRY_BAD_TIMESTAMP:      return "clock not synchronised";
        case TELEMETRY_MOISTURE_RANGE:     return "moisture out of range";
        case TELEMETRY_TEMPERATURE_RANGE:  return "temperature out of range";
        case TELEMETRY_PH_RANGE:           return "pH out of range";
        case TELEMETRY_EC_RANGE:           return "EC out of range";
        case TELEMETRY_NPK_RANGE:          return "NPK out of range";
        default:                           return "buffer too small";
    }
}
