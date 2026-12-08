#include <unity.h>
#include <string.h>
#include <stdio.h>
#include "config.h"
#include "pump_log.h"

void setUp(void) { pump_log_set_sink(NULL); pump_log_set_color(PUMP_LOG_COLOR != 0); }  /* each test starts from the config default */
void tearDown(void) {}

static char g_last[256]; static int g_lines;
static void capture(const char* line, size_t n) { memcpy(g_last, line, n); g_last[n] = '\0'; ++g_lines; }

void test_plain_format_keeps_the_searchable_prefix_and_has_no_escape_codes(void) {
    char out[128];
    pump_log_format(out, sizeof(out), PUMP_LOG_RX, false, "Command received | id=%s", "123");
    TEST_ASSERT_EQUAL_STRING("[PUMP][RX] Command received | id=123", out);
    TEST_ASSERT_NULL(strchr(out, '\x1b'));
}

void test_every_tag_has_the_specified_colour_and_is_reset(void) {
    struct { PumpLogTag tag; const char* code; const char* name; } expect[] = {
        { PUMP_LOG_RX,         "\x1b[36m", "RX" },          /* cyan */
        { PUMP_LOG_ACCEPTED,   "\x1b[32m", "ACCEPTED" },    /* green */
        { PUMP_LOG_STATE,      "\x1b[92m", "STATE" },       /* bright green */
        { PUMP_LOG_ACK,        "\x1b[35m", "ACK" },         /* magenta */
        { PUMP_LOG_REJECTED,   "\x1b[31m", "REJECTED" },    /* red */
        { PUMP_LOG_FAILSAFE,   "\x1b[33m", "FAILSAFE" },    /* yellow */
        { PUMP_LOG_MODE,       "\x1b[94m", "MODE" },        /* bright blue */
        { PUMP_LOG_SIMULATION, "\x1b[35m", "SIMULATION" },  /* magenta */
    };
    for (size_t i = 0; i < sizeof(expect) / sizeof(expect[0]); ++i) {
        char out[128], want[128];
        pump_log_format(out, sizeof(out), expect[i].tag, true, "msg");
        snprintf(want, sizeof(want), "%s[PUMP][%s] msg\x1b[0m", expect[i].code, expect[i].name);
        TEST_ASSERT_EQUAL_STRING(want, out);
    }
}

void test_colour_never_leaks_past_the_line_even_when_truncated(void) {
    char out[40];
    pump_log_format(out, sizeof(out), PUMP_LOG_ACK, true, "%s", "this message is much longer than the buffer allows");
    size_t n = strlen(out);
    TEST_ASSERT_TRUE(n < sizeof(out));
    TEST_ASSERT_EQUAL_STRING(PUMP_ANSI_RESET, out + n - strlen(PUMP_ANSI_RESET));
    TEST_ASSERT_EQUAL_INT(0, strncmp(out, "\x1b[35m[PUMP][ACK] ", 16));
}

void test_tiny_buffers_do_not_overflow(void) {
    char out[4];
    pump_log_format(out, sizeof(out), PUMP_LOG_RX, true, "abc");
    TEST_ASSERT_TRUE(strlen(out) < sizeof(out));
    TEST_ASSERT_EQUAL_UINT(0, pump_log_format(NULL, 10, PUMP_LOG_RX, true, "x"));
}

void test_switch_disables_colours_at_run_time_and_lines_end_with_newline(void) {
    pump_log_set_sink(capture);
    pump_log_set_color(true);
    pump_logf(PUMP_LOG_STATE, "Logical Pump state updated: %s", "ON");
    TEST_ASSERT_EQUAL_STRING("\x1b[92m[PUMP][STATE] Logical Pump state updated: ON\x1b[0m\n", g_last);
    pump_log_set_color(false);
    pump_logf(PUMP_LOG_STATE, "Logical Pump state updated: %s", "OFF");
    TEST_ASSERT_EQUAL_STRING("[PUMP][STATE] Logical Pump state updated: OFF\n", g_last);
    TEST_ASSERT_NULL(strchr(g_last, '\x1b'));
    pump_log_set_sink(NULL);
}

void test_default_follows_the_config_flag(void) {
    TEST_ASSERT_EQUAL(PUMP_LOG_COLOR != 0, pump_log_color_enabled());
}

int main(int, char**) {
    UNITY_BEGIN();
    RUN_TEST(test_plain_format_keeps_the_searchable_prefix_and_has_no_escape_codes);
    RUN_TEST(test_every_tag_has_the_specified_colour_and_is_reset);
    RUN_TEST(test_colour_never_leaks_past_the_line_even_when_truncated);
    RUN_TEST(test_tiny_buffers_do_not_overflow);
    RUN_TEST(test_switch_disables_colours_at_run_time_and_lines_end_with_newline);
    RUN_TEST(test_default_follows_the_config_flag);
    return UNITY_END();
}
