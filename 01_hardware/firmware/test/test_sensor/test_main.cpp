#include <unity.h>
#include <string.h>
#include "config.h"
#include "sensor.h"

#ifdef ARDUINO
#include <Arduino.h>
#endif

void setUp(void) {}
void tearDown(void) {}

/* Raw registers in the confirmed order: moisture, temperature, EC, pH, N, P, K. */
static void base(uint16_t r[7]) {
    r[SENSOR_REG_MOISTURE] = 455;     /* 45.5 %  (raw / 10, example from the wiring guide) */
    r[SENSOR_REG_TEMPERATURE] = 245;  /* 24.5 C  (raw / 10) */
    r[SENSOR_REG_EC] = 1200;          /* used as is */
    r[SENSOR_REG_PH] = 68;            /* 6.8     (raw / 10) */
    r[SENSOR_REG_NITROGEN] = 40;
    r[SENSOR_REG_PHOSPHORUS] = 20;
    r[SENSOR_REG_POTASSIUM] = 30;
}

void test_scaling_follows_the_wiring_guide(void) {
    uint16_t r[7]; base(r);
    SensorReadings s;
    TEST_ASSERT_EQUAL_INT(SENSOR_OK, sensor_decode(r, 7, &s));
    TEST_ASSERT_FLOAT_WITHIN(0.001, 45.5, s.moisture_pct);
    TEST_ASSERT_FLOAT_WITHIN(0.001, 24.5, s.temperature_c);
    TEST_ASSERT_FLOAT_WITHIN(0.001, 6.8, s.ph);
    TEST_ASSERT_TRUE(s.has_ec);
    TEST_ASSERT_EQUAL_UINT16(1200, s.ec_us_cm);                 /* NOT divided by 10 */
    TEST_ASSERT_EQUAL_UINT16(40, s.nitrogen_mg_kg);
    TEST_ASSERT_EQUAL_UINT16(20, s.phosphorus_mg_kg);
    TEST_ASSERT_EQUAL_UINT16(30, s.potassium_mg_kg);
}

void test_negative_temperature_is_signed(void) {
    uint16_t r[7]; base(r);
    r[SENSOR_REG_TEMPERATURE] = 0xFFF6;                          /* -10 -> -1.0 C */
    SensorReadings s;
    TEST_ASSERT_EQUAL_INT(SENSOR_OK, sensor_decode(r, 7, &s));
    TEST_ASSERT_FLOAT_WITHIN(0.001, -1.0, s.temperature_c);
    r[SENSOR_REG_TEMPERATURE] = (uint16_t)(int16_t)-400;         /* -40.0 C: lowest allowed */
    TEST_ASSERT_EQUAL_INT(SENSOR_OK, sensor_decode(r, 7, &s));
    r[SENSOR_REG_TEMPERATURE] = (uint16_t)(int16_t)-401;
    TEST_ASSERT_EQUAL_INT(SENSOR_OUT_OF_RANGE, sensor_decode(r, 7, &s));
}

void test_values_outside_the_schema_limits_are_refused(void) {
    uint16_t r[7]; SensorReadings s;
    base(r); r[SENSOR_REG_MOISTURE] = 1000;                      /* 100.0 % is allowed */
    TEST_ASSERT_EQUAL_INT(SENSOR_OK, sensor_decode(r, 7, &s));
    base(r); r[SENSOR_REG_MOISTURE] = 1001;
    TEST_ASSERT_EQUAL_INT(SENSOR_OUT_OF_RANGE, sensor_decode(r, 7, &s));
    base(r); r[SENSOR_REG_TEMPERATURE] = 801;
    TEST_ASSERT_EQUAL_INT(SENSOR_OUT_OF_RANGE, sensor_decode(r, 7, &s));
    base(r); r[SENSOR_REG_PH] = 140;                             /* pH 14.0: full scale allowed */
    TEST_ASSERT_EQUAL_INT(SENSOR_OK, sensor_decode(r, 7, &s));
    base(r); r[SENSOR_REG_PH] = 141;
    TEST_ASSERT_EQUAL_INT(SENSOR_OUT_OF_RANGE, sensor_decode(r, 7, &s));
    base(r); r[SENSOR_REG_EC] = 20000;
    TEST_ASSERT_EQUAL_INT(SENSOR_OK, sensor_decode(r, 7, &s));
    base(r); r[SENSOR_REG_EC] = 20001;
    TEST_ASSERT_EQUAL_INT(SENSOR_OUT_OF_RANGE, sensor_decode(r, 7, &s));
    base(r); r[SENSOR_REG_POTASSIUM] = 1999;
    TEST_ASSERT_EQUAL_INT(SENSOR_OK, sensor_decode(r, 7, &s));
    base(r); r[SENSOR_REG_POTASSIUM] = 2000;
    TEST_ASSERT_EQUAL_INT(SENSOR_OUT_OF_RANGE, sensor_decode(r, 7, &s));
}

void test_bad_arguments_and_short_register_blocks(void) {
    uint16_t r[7]; base(r);
    SensorReadings s;
    TEST_ASSERT_EQUAL_INT(SENSOR_BAD_COUNT, sensor_decode(r, 6, &s));
    TEST_ASSERT_EQUAL_INT(SENSOR_BAD_ARGUMENT, sensor_decode(NULL, 7, &s));
    TEST_ASSERT_EQUAL_INT(SENSOR_BAD_ARGUMENT, sensor_decode(r, 7, NULL));
}

void test_register_order_is_the_confirmed_one(void) {
    TEST_ASSERT_EQUAL_INT(0, SENSOR_REG_MOISTURE);
    TEST_ASSERT_EQUAL_INT(1, SENSOR_REG_TEMPERATURE);
    TEST_ASSERT_EQUAL_INT(2, SENSOR_REG_EC);
    TEST_ASSERT_EQUAL_INT(3, SENSOR_REG_PH);
    TEST_ASSERT_EQUAL_INT(4, SENSOR_REG_NITROGEN);
    TEST_ASSERT_EQUAL_INT(5, SENSOR_REG_PHOSPHORUS);
    TEST_ASSERT_EQUAL_INT(6, SENSOR_REG_POTASSIUM);
}

void test_map_verification_flag_follows_the_configuration(void) {
#if SENSOR_SIMULATION
    TEST_ASSERT_TRUE(sensor_map_is_verified());
#else
    TEST_ASSERT_EQUAL_INT(SENSOR_REGISTER_MAP_VERIFIED != 0, sensor_map_is_verified());
#endif
}

static void run_all(void) {
    UNITY_BEGIN();
    RUN_TEST(test_scaling_follows_the_wiring_guide);
    RUN_TEST(test_negative_temperature_is_signed);
    RUN_TEST(test_values_outside_the_schema_limits_are_refused);
    RUN_TEST(test_bad_arguments_and_short_register_blocks);
    RUN_TEST(test_register_order_is_the_confirmed_one);
    RUN_TEST(test_map_verification_flag_follows_the_configuration);
}

#ifdef ARDUINO
void setup() { delay(2000); run_all(); UNITY_END(); }
void loop() {}
#else
int main(int, char**) { run_all(); return UNITY_END(); }
#endif
