#include <unity.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "config.h"
#include "telemetry.h"

#ifdef ARDUINO
#include <Arduino.h>
#endif

void setUp(void) {}
void tearDown(void) {}

#define TS 1790000000LL

static TelemetryInput sample(void) {
    TelemetryInput in;
    memset(&in, 0, sizeof(in));
    in.device_id = "esp32_station_01";
    in.timestamp = TS;
    in.sensors.moisture_pct = 45.5f;
    in.sensors.temperature_c = 24.5f;
    in.sensors.ph = 6.8f;
    in.sensors.has_ec = true;  in.sensors.ec_us_cm = 1200;
    in.sensors.has_n = in.sensors.has_p = in.sensors.has_k = true;
    in.sensors.nitrogen_mg_kg = 40; in.sensors.phosphorus_mg_kg = 20; in.sensors.potassium_mg_kg = 30;
    in.pump_state = false;
    return in;
}

/* Reads a fixture from test/fixtures (tests run from the project root) and strips trailing whitespace. */
static bool read_fixture(const char* name, char* out, size_t cap) {
#ifdef ARDUINO
    (void)name; (void)out; (void)cap;
    return false;
#else
    char path[128];
    snprintf(path, sizeof(path), "test/fixtures/%s", name);
    FILE* f = fopen(path, "rb");
    if (!f) return false;
    size_t n = fread(out, 1, cap - 1, f);
    fclose(f);
    while (n > 0 && (out[n - 1] == '\n' || out[n - 1] == '\r' || out[n - 1] == ' ')) --n;
    out[n] = '\0';
    return true;
#endif
}

void test_full_message_matches_the_fixture_the_backend_validates(void) {
    TelemetryInput in = sample();
    char json[MQTT_BUFFER_SIZE]; size_t len = 0;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_OK, telemetry_build(&in, json, sizeof(json), &len));
    TEST_ASSERT_EQUAL_INT(strlen(json), len);

#ifndef ARDUINO
    char fixture[MQTT_BUFFER_SIZE];
    TEST_ASSERT_TRUE_MESSAGE(read_fixture("telemetry_full.json", fixture, sizeof(fixture)), "fixture missing (run from the project root)");
    TEST_ASSERT_EQUAL_STRING(fixture, json);
#endif
    TEST_ASSERT_EQUAL_STRING(
        "{\"schema_version\":2,\"device_id\":\"esp32_station_01\",\"timestamp\":1790000000,"
        "\"sensors\":{\"soil_moisture_pct\":45.5,\"soil_temperature_c\":24.5,\"soil_ec_us_cm\":1200,"
        "\"soil_ph\":6.8,\"nitrogen_mg_kg\":40,\"phosphorus_mg_kg\":20,\"potassium_mg_kg\":30},"
        "\"actuators\":{\"pump_state\":false}}", json);
}

void test_unavailable_measurements_are_null_never_zero(void) {
    TelemetryInput in = sample();
    in.sensors.has_ec = false; in.sensors.has_n = in.sensors.has_p = in.sensors.has_k = false;
    in.pump_state = true;
    char json[MQTT_BUFFER_SIZE];
    TEST_ASSERT_EQUAL_INT(TELEMETRY_OK, telemetry_build(&in, json, sizeof(json), NULL));
    TEST_ASSERT_TRUE(strstr(json, "\"soil_ec_us_cm\":null") != NULL);
    TEST_ASSERT_TRUE(strstr(json, "\"nitrogen_mg_kg\":null,\"phosphorus_mg_kg\":null,\"potassium_mg_kg\":null") != NULL);
    TEST_ASSERT_TRUE(strstr(json, "\"pump_state\":true") != NULL);
#ifndef ARDUINO
    char fixture[MQTT_BUFFER_SIZE];
    TEST_ASSERT_TRUE(read_fixture("telemetry_ec_npk_unavailable.json", fixture, sizeof(fixture)));
    TEST_ASSERT_EQUAL_STRING(fixture, json);
#endif
}

void test_boundary_values_are_accepted(void) {
    TelemetryInput in = sample();
    in.sensors.moisture_pct = 100.0f; in.sensors.temperature_c = -40.0f; in.sensors.ph = 14.0f;
    in.sensors.ec_us_cm = LIMIT_EC_MAX; in.sensors.potassium_mg_kg = LIMIT_NPK_MAX;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_OK, telemetry_validate(&in));
    in.sensors.moisture_pct = 0.0f; in.sensors.temperature_c = 80.0f; in.sensors.ph = 0.0f;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_OK, telemetry_validate(&in));
}

void test_messages_the_backend_would_reject_are_never_built(void) {
    char json[MQTT_BUFFER_SIZE];
    TelemetryInput in = sample(); in.sensors.moisture_pct = 100.5f;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_MOISTURE_RANGE, telemetry_build(&in, json, sizeof(json), NULL));
    in = sample(); in.sensors.temperature_c = 80.5f;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_TEMPERATURE_RANGE, telemetry_validate(&in));
    in = sample(); in.sensors.ph = 14.5f;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_PH_RANGE, telemetry_validate(&in));
    in = sample(); in.sensors.ec_us_cm = LIMIT_EC_MAX + 1;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_EC_RANGE, telemetry_validate(&in));
    in = sample(); in.sensors.nitrogen_mg_kg = LIMIT_NPK_MAX + 1;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_NPK_RANGE, telemetry_validate(&in));
    in = sample(); in.sensors.moisture_pct = NAN;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_MOISTURE_RANGE, telemetry_validate(&in));
    in = sample(); in.device_id = "";
    TEST_ASSERT_EQUAL_INT(TELEMETRY_BAD_DEVICE_ID, telemetry_validate(&in));
    in = sample(); in.device_id = NULL;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_BAD_DEVICE_ID, telemetry_validate(&in));
}

void test_unsynchronised_clock_is_never_published(void) {
    TelemetryInput in = sample();
    in.timestamp = 0;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_BAD_TIMESTAMP, telemetry_validate(&in));
    in.timestamp = 12345;                                  /* ~1970: an unsynchronised ESP32 clock */
    TEST_ASSERT_EQUAL_INT(TELEMETRY_BAD_TIMESTAMP, telemetry_validate(&in));
    in.timestamp = MIN_VALID_UNIX_TIME;
    TEST_ASSERT_EQUAL_INT(TELEMETRY_OK, telemetry_validate(&in));
}

void test_small_buffer_is_reported_not_truncated(void) {
    TelemetryInput in = sample();
    char tiny[40];
    TEST_ASSERT_EQUAL_INT(TELEMETRY_BUFFER_TOO_SMALL, telemetry_build(&in, tiny, sizeof(tiny), NULL));
}

void test_device_id_is_escaped(void) {
    TelemetryInput in = sample();
    in.device_id = "a\"b\\c";
    char json[MQTT_BUFFER_SIZE];
    TEST_ASSERT_EQUAL_INT(TELEMETRY_OK, telemetry_build(&in, json, sizeof(json), NULL));
    TEST_ASSERT_TRUE(strstr(json, "\"device_id\":\"a\\\"b\\\\c\"") != NULL);
}

static void run_all(void) {
    UNITY_BEGIN();
    RUN_TEST(test_full_message_matches_the_fixture_the_backend_validates);
    RUN_TEST(test_unavailable_measurements_are_null_never_zero);
    RUN_TEST(test_boundary_values_are_accepted);
    RUN_TEST(test_messages_the_backend_would_reject_are_never_built);
    RUN_TEST(test_unsynchronised_clock_is_never_published);
    RUN_TEST(test_small_buffer_is_reported_not_truncated);
    RUN_TEST(test_device_id_is_escaped);
}

#ifdef ARDUINO
void setup() { delay(2000); run_all(); UNITY_END(); }
void loop() {}
#else
int main(int, char**) { run_all(); return UNITY_END(); }
#endif
