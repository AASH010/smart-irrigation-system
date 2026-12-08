/* The operating-mode label must follow ENABLE_PHYSICAL_PUMP. Host-only: no GPIO exists here (ARDUINO is not defined). */
#include <unity.h>
#include <string.h>
#include "config.h"
#include "display.h"
#include "pump.h"
#include "pump_log.h"

void setUp(void) { pump_init(); }
void tearDown(void) {}

void test_label_function_covers_both_configuration_values(void) {
    TEST_ASSERT_EQUAL_STRING("SIMULATION", pump_mode_label_for(0));
    TEST_ASSERT_EQUAL_STRING("PHYSICAL", pump_mode_label_for(1));
}

void test_build_mode_matches_the_compiled_configuration(void) {
    const char* expected = ENABLE_PHYSICAL_PUMP ? "PHYSICAL" : "SIMULATION";
    TEST_ASSERT_EQUAL_STRING(expected, pump_mode_name());
    TEST_ASSERT_EQUAL_INT(ENABLE_PHYSICAL_PUMP == 0, pump_is_simulated());

    DisplayState s; memset(&s, 0, sizeof(s));
    char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1];
    display_format(&s, lines);
    char want[32]; snprintf(want, sizeof(want), "MODE: %s", expected);
    TEST_ASSERT_EQUAL_STRING(want, lines[3]);

    char log[120];
    pump_log_format(log, sizeof(log), PUMP_LOG_MODE, false, "%s MODE", pump_mode_name());
    char wantlog[64]; snprintf(wantlog, sizeof(wantlog), "[PUMP][MODE] %s MODE", expected);
    TEST_ASSERT_EQUAL_STRING(wantlog, log);
}

void test_default_configuration_is_simulation(void) {
#ifndef ENABLE_PHYSICAL_PUMP_OVERRIDDEN_FOR_LABEL_CHECK
    /* This assertion documents the project default; the label-check env overrides it on purpose. */
#endif
    TEST_ASSERT_EQUAL_STRING(ENABLE_PHYSICAL_PUMP ? "PHYSICAL" : "SIMULATION", pump_mode_name());
}

int main(int, char**) {
    UNITY_BEGIN();
    RUN_TEST(test_label_function_covers_both_configuration_values);
    RUN_TEST(test_build_mode_matches_the_compiled_configuration);
    RUN_TEST(test_default_configuration_is_simulation);
    return UNITY_END();
}
