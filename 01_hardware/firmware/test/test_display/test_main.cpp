#include <unity.h>
#include <string.h>
#include "display.h"
#include "pump.h"

#ifdef ARDUINO
#include <Arduino.h>
#endif

void setUp(void) {}
void tearDown(void) {}

static DisplayState healthy(void) {
    DisplayState s;
    memset(&s, 0, sizeof(s));
    s.have_readings = true; s.sensor_ok = true; s.map_verified = true;
    s.readings.moisture_pct = 45.5f; s.readings.temperature_c = 24.5f; s.readings.ph = 6.8f;
    s.readings.has_ec = true; s.readings.ec_us_cm = 1200;
    s.readings.has_n = s.readings.has_p = s.readings.has_k = true;
    s.readings.nitrogen_mg_kg = 40; s.readings.phosphorus_mg_kg = 20; s.readings.potassium_mg_kg = 30;
    s.wifi_ok = s.mqtt_ok = s.time_ok = true;
    return s;
}

static void check_width(char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1]) {
    for (int i = 0; i < DISPLAY_LINES; ++i) TEST_ASSERT_TRUE(strlen(lines[i]) <= DISPLAY_COLUMNS);
}

void test_page0_shows_sensors_pump_state_and_mode(void) {
    DisplayState s = healthy();
    char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1];
    display_format(&s, lines);
    TEST_ASSERT_EQUAL_STRING("M:45.5% T:24.5C", lines[0]);
    TEST_ASSERT_EQUAL_STRING("pH:6.8 EC:1200", lines[1]);
    TEST_ASSERT_EQUAL_STRING("PUMP: OFF W+ M+ T+", lines[2]);
    TEST_ASSERT_EQUAL_STRING("MODE: SIMULATION", lines[3]);        /* ENABLE_PHYSICAL_PUMP == 0 in the real configuration */
    check_width(lines);
}

void test_page1_shows_npk_last_command_and_keeps_pump_and_mode(void) {
    DisplayState s = healthy(); s.page = 1; s.pump_on = true;
    strcpy(s.pump_event, "OK ON");
    char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1];
    display_format(&s, lines);
    TEST_ASSERT_EQUAL_STRING("N:40 P:20 K:30", lines[0]);
    TEST_ASSERT_EQUAL_STRING("CMD: OK ON", lines[1]);
    TEST_ASSERT_EQUAL_STRING("PUMP: ON  W+ M+ T+", lines[2]);
    TEST_ASSERT_EQUAL_STRING("MODE: SIMULATION", lines[3]);
    check_width(lines);
}

void test_pump_and_mode_are_visible_on_both_pages_in_every_state(void) {
    for (int page = 0; page < 2; ++page) {
        for (int on = 0; on < 2; ++on) {
            DisplayState s = healthy(); s.page = (uint8_t)page; s.pump_on = on != 0;
            s.sensor_ok = (page == 0); s.sensor_error = "no response";
            char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1];
            display_format(&s, lines);
            TEST_ASSERT_NOT_NULL(strstr(lines[2], on ? "PUMP: ON" : "PUMP: OFF"));
            TEST_ASSERT_EQUAL_STRING("MODE: SIMULATION", lines[3]);
        }
    }
}

void test_mode_label_follows_the_configuration_value(void) {
    DisplayState s = healthy();
    char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1];
    display_format_with_mode(&s, pump_mode_label_for(0), lines);
    TEST_ASSERT_EQUAL_STRING("MODE: SIMULATION", lines[3]);
    display_format_with_mode(&s, pump_mode_label_for(1), lines);   /* label selection only: no output is driven */
    TEST_ASSERT_EQUAL_STRING("MODE: PHYSICAL", lines[3]);
    check_width(lines);
}

void test_unavailable_values_are_shown_as_dashes_not_zero(void) {
    DisplayState s = healthy();
    s.readings.has_ec = false; s.readings.has_k = false;
    char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1];
    display_format(&s, lines);
    TEST_ASSERT_EQUAL_STRING("pH:6.8 EC:--", lines[1]);
    s.page = 1;
    display_format(&s, lines);
    TEST_ASSERT_EQUAL_STRING("NPK:--", lines[0]);
}

void test_faults_are_visible(void) {
    DisplayState s = healthy();
    s.sensor_ok = false; s.sensor_error = "no response";
    s.wifi_ok = false; s.pump_on = true;
    char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1];
    display_format(&s, lines);
    TEST_ASSERT_EQUAL_STRING("SENSOR: no response", lines[1]);
    TEST_ASSERT_EQUAL_STRING("PUMP: ON  W- M+ T+", lines[2]);

    DisplayState u = healthy(); u.map_verified = false; u.page = 1;
    display_format(&u, lines);
    TEST_ASSERT_EQUAL_STRING("REG MAP UNVERIFIED", lines[0]);
    TEST_ASSERT_EQUAL_STRING("CMD: none yet", lines[1]);

    DisplayState none; memset(&none, 0, sizeof(none));
    display_format(&none, lines);
    TEST_ASSERT_EQUAL_STRING("Waiting for sensor", lines[0]);
    TEST_ASSERT_EQUAL_STRING("MODE: SIMULATION", lines[3]);
}

void test_rejected_command_event_does_not_show_the_requested_state_as_pump_state(void) {
    DisplayState s = healthy(); s.page = 1; s.pump_on = false;        /* expired ON was rejected: pump stays OFF */
    strcpy(s.pump_event, "REJ expired");
    char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1];
    display_format(&s, lines);
    TEST_ASSERT_EQUAL_STRING("CMD: REJ expired", lines[1]);
    TEST_ASSERT_EQUAL_STRING("PUMP: OFF W+ M+ T+", lines[2]);
}

static void run_all(void) {
    UNITY_BEGIN();
    RUN_TEST(test_page0_shows_sensors_pump_state_and_mode);
    RUN_TEST(test_page1_shows_npk_last_command_and_keeps_pump_and_mode);
    RUN_TEST(test_pump_and_mode_are_visible_on_both_pages_in_every_state);
    RUN_TEST(test_mode_label_follows_the_configuration_value);
    RUN_TEST(test_unavailable_values_are_shown_as_dashes_not_zero);
    RUN_TEST(test_faults_are_visible);
    RUN_TEST(test_rejected_command_event_does_not_show_the_requested_state_as_pump_state);
}

#ifdef ARDUINO
void setup() { delay(2000); run_all(); UNITY_END(); }
void loop() {}
#else
int main(int, char**) { run_all(); return UNITY_END(); }
#endif
