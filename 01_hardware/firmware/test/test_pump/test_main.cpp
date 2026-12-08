#include <unity.h>
#include <stdio.h>
#include <string.h>
#include "config.h"
#include "pump.h"
#include "pump_command.h"

#ifdef ARDUINO
#include <Arduino.h>
#endif

#define NOW 1790000005LL

void setUp(void) { pump_init(); pump_set_clock(NULL); }
void tearDown(void) {}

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

static const char* ON_CMD =
    "{\"schema\":1,\"command_id\":\"cmd-0001\",\"device_id\":\"esp32_station_01\",\"pump_state\":true,"
    "\"issued_at\":1790000000,\"expires_at\":1790000030,\"source\":\"AUTO\"}";

static bool handle(const char* json, int64_t now_unix, char* ack, size_t cap) {
    return pump_process_command(json, strlen(json), now_unix, 1000, ack, cap);
}

/* ------------------------------------------------------------------ parser */
void test_parser_reads_a_backend_command(void) {
    PumpCommand c;
    TEST_ASSERT_EQUAL_INT(PUMP_PARSE_OK, pump_command_parse(ON_CMD, strlen(ON_CMD), &c));
    TEST_ASSERT_TRUE(c.has_command_id && c.has_device_id && c.has_pump_state && c.pump_state_is_bool);
    TEST_ASSERT_EQUAL_STRING("cmd-0001", c.command_id);
    TEST_ASSERT_EQUAL_STRING("esp32_station_01", c.device_id);
    TEST_ASSERT_EQUAL_STRING("AUTO", c.source);
    TEST_ASSERT_TRUE(c.pump_state);
    TEST_ASSERT_TRUE(c.has_expires_at);
    TEST_ASSERT_EQUAL_INT64(1790000030LL, c.expires_at);
}

void test_parser_accepts_whitespace_key_order_and_unknown_keys(void) {
    const char* json = " {\n \"unknown\" : null , \"pump_state\" : false ,\t\"command_id\":\"x\\\"y\", \"n\": -1.5e2 } \n";
    PumpCommand c;
    TEST_ASSERT_EQUAL_INT(PUMP_PARSE_OK, pump_command_parse(json, strlen(json), &c));
    TEST_ASSERT_TRUE(c.has_pump_state && c.pump_state_is_bool && !c.pump_state);
    TEST_ASSERT_EQUAL_STRING("x\"y", c.command_id);
}

void test_parser_rejects_malformed_nested_and_oversized_input(void) {
    PumpCommand c;
    const char* bad[] = {
        "", "   ", "nonsense", "{", "{\"a\":", "{\"a\":1,}", "{\"a\":1} trailing", "{\"a\" 1}",
        "{\"a\":tru}", "{\"a\":\"unterminated}", "{\"a\":\"\\u0041\"}", "[1,2]", "{\"a\":1 \"b\":2}",
    };
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); ++i) {
        TEST_ASSERT_TRUE(pump_command_parse(bad[i], strlen(bad[i]), &c) != PUMP_PARSE_OK);
    }
    TEST_ASSERT_EQUAL_INT(PUMP_PARSE_NOT_FLAT, pump_command_parse("{\"a\":{\"b\":1}}", 14, &c));
    TEST_ASSERT_EQUAL_INT(PUMP_PARSE_NOT_FLAT, pump_command_parse("{\"a\":[1]}", 9, &c));

    char big[200];
    snprintf(big, sizeof(big), "{\"command_id\":\"%0100d\"}", 7);               /* id longer than 63 */
    TEST_ASSERT_EQUAL_INT(PUMP_PARSE_TOO_LONG, pump_command_parse(big, strlen(big), &c));
    TEST_ASSERT_EQUAL_INT(PUMP_PARSE_EMPTY, pump_command_parse(NULL, 0, &c));
}

void test_pump_state_must_be_a_boolean(void) {
    PumpCommand c;
    const char* j1 = "{\"command_id\":\"a\",\"pump_state\":\"true\"}";
    TEST_ASSERT_EQUAL_INT(PUMP_PARSE_OK, pump_command_parse(j1, strlen(j1), &c));
    TEST_ASSERT_TRUE(c.has_pump_state && !c.pump_state_is_bool);
    const char* j2 = "{\"command_id\":\"a\",\"pump_state\":1}";
    TEST_ASSERT_EQUAL_INT(PUMP_PARSE_OK, pump_command_parse(j2, strlen(j2), &c));
    TEST_ASSERT_TRUE(c.has_pump_state && !c.pump_state_is_bool);
}

/* ------------------------------------------------------------------ decisions */
void test_valid_on_command_turns_the_pump_on_and_acknowledges(void) {
    char ack[320];
    TEST_ASSERT_TRUE(handle(ON_CMD, NOW, ack, sizeof(ack)));
    TEST_ASSERT_TRUE(pump_is_on());
#ifndef ARDUINO
    char fixture[320];
    TEST_ASSERT_TRUE(read_fixture("pump_ack_accepted.json", fixture, sizeof(fixture)));
    TEST_ASSERT_EQUAL_STRING(fixture, ack);
#endif
}

void test_expired_on_command_is_rejected_and_the_pump_stays_off(void) {
    const char* cmd = "{\"command_id\":\"cmd-0002\",\"device_id\":\"esp32_station_01\",\"pump_state\":true,\"expires_at\":1790000000}";
    char ack[320];
    TEST_ASSERT_TRUE(handle(cmd, 1790000100LL, ack, sizeof(ack)));
    TEST_ASSERT_FALSE(pump_is_on());
#ifndef ARDUINO
    char fixture[320];
    TEST_ASSERT_TRUE(read_fixture("pump_ack_rejected_expired.json", fixture, sizeof(fixture)));
    TEST_ASSERT_EQUAL_STRING(fixture, ack);
#endif
}

void test_on_is_refused_without_a_synchronised_clock(void) {
    char ack[320];
    TEST_ASSERT_TRUE(handle(ON_CMD, 0, ack, sizeof(ack)));
    TEST_ASSERT_FALSE(pump_is_on());
    TEST_ASSERT_TRUE(strstr(ack, "\"reason\":\"time_not_synced\"") != NULL);
    TEST_ASSERT_TRUE(strstr(ack, "\"result\":\"rejected\"") != NULL);
    TEST_ASSERT_TRUE(strstr(ack, "\"timestamp\":0") != NULL);
}

void test_off_is_always_applied_even_expired_or_without_a_clock(void) {
    char ack[320];
    TEST_ASSERT_TRUE(handle(ON_CMD, NOW, ack, sizeof(ack)));
    TEST_ASSERT_TRUE(pump_is_on());
    const char* off = "{\"command_id\":\"cmd-off\",\"pump_state\":false,\"expires_at\":1}";   /* long expired */
    TEST_ASSERT_TRUE(handle(off, 0, ack, sizeof(ack)));                                         /* and no clock */
    TEST_ASSERT_FALSE(pump_is_on());
    TEST_ASSERT_TRUE(strstr(ack, "\"result\":\"accepted\"") != NULL);
    TEST_ASSERT_TRUE(strstr(ack, "\"reported_state\":false") != NULL);
}

void test_invalid_pump_state_is_rejected(void) {
    char ack[320];
    const char* cmd = "{\"command_id\":\"c9\",\"pump_state\":\"on\"}";
    TEST_ASSERT_TRUE(handle(cmd, NOW, ack, sizeof(ack)));
    TEST_ASSERT_TRUE(strstr(ack, "\"reason\":\"invalid_pump_state\"") != NULL);
    TEST_ASSERT_FALSE(pump_is_on());
    const char* missing = "{\"command_id\":\"c10\"}";
    TEST_ASSERT_TRUE(handle(missing, NOW, ack, sizeof(ack)));
    TEST_ASSERT_TRUE(strstr(ack, "\"reason\":\"invalid_pump_state\"") != NULL);
}

void test_messages_that_cannot_or_must_not_be_answered_are_ignored(void) {
    char ack[320];
    TEST_ASSERT_FALSE(handle("not json", NOW, ack, sizeof(ack)));
    TEST_ASSERT_FALSE(handle("{\"pump_state\":true}", NOW, ack, sizeof(ack)));                          /* no command_id */
    TEST_ASSERT_FALSE(handle("{\"command_id\":\"\",\"pump_state\":true}", NOW, ack, sizeof(ack)));
    TEST_ASSERT_FALSE(handle("{\"command_id\":\"z\",\"device_id\":\"other\",\"pump_state\":true}", NOW, ack, sizeof(ack)));
    TEST_ASSERT_FALSE(pump_is_on());
    TEST_ASSERT_FALSE(pump_process_command(ON_CMD, strlen(ON_CMD), NOW, 0, ack, 10));                    /* ack buffer too small */
}

void test_duplicate_command_id_is_answered_identically_and_acted_on_once(void) {
    char first[320], second[320];
    TEST_ASSERT_TRUE(handle(ON_CMD, NOW, first, sizeof(first)));
    const char* off = "{\"command_id\":\"cmd-off\",\"pump_state\":false}";
    char ignore[320];
    TEST_ASSERT_TRUE(handle(off, NOW, ignore, sizeof(ignore)));
    TEST_ASSERT_FALSE(pump_is_on());
    TEST_ASSERT_TRUE(handle(ON_CMD, NOW + 1, second, sizeof(second)));      /* redelivery of cmd-0001 */
    TEST_ASSERT_EQUAL_STRING(first, second);
    TEST_ASSERT_FALSE(pump_is_on());                                        /* NOT switched on again */
}

/* ------------------------------------------------------------------ failsafe */
void test_device_failsafe_switches_the_pump_off(void) {
    char ack[320];
    pump_process_command(ON_CMD, strlen(ON_CMD), NOW, 1000, ack, sizeof(ack));
    TEST_ASSERT_TRUE(pump_is_on());
    TEST_ASSERT_FALSE(pump_tick(1000 + PUMP_DEVICE_MAX_ON_MS - 1));
    TEST_ASSERT_TRUE(pump_is_on());
    TEST_ASSERT_TRUE(pump_tick(1000 + PUMP_DEVICE_MAX_ON_MS));
    TEST_ASSERT_FALSE(pump_is_on());
    TEST_ASSERT_FALSE(pump_tick(1000 + PUMP_DEVICE_MAX_ON_MS + 5));         /* nothing left to stop */
}

void test_failsafe_survives_the_millis_rollover(void) {
    char ack[320];
    const uint32_t start = 0xFFFFFF00u;                                     /* millis() about to wrap */
    pump_process_command(ON_CMD, strlen(ON_CMD), NOW, start, ack, sizeof(ack));
    TEST_ASSERT_FALSE(pump_tick(start + 1000));
    TEST_ASSERT_TRUE(pump_tick((uint32_t)(start + PUMP_DEVICE_MAX_ON_MS))); /* wraps past zero */
}

void test_relay_is_active_high(void) {
    TEST_ASSERT_EQUAL_INT(1, RELAY_ACTIVE_LEVEL);             /* HIGH energises the relay */
    TEST_ASSERT_EQUAL_INT(1, pump_relay_level(true));          /* pump ON  -> HIGH */
    TEST_ASSERT_EQUAL_INT(0, pump_relay_level(false));         /* pump OFF -> LOW  */
}

void test_pump_is_simulated_by_default_and_starts_off(void) {
    TEST_ASSERT_FALSE(pump_is_on());
    TEST_ASSERT_EQUAL_INT(ENABLE_PHYSICAL_PUMP == 0, pump_is_simulated());
}


/* ------------------------------------------------------------------ outcome, timing, mode, state counter */
static uint32_t g_fake_ms;
static uint32_t fake_clock(void) { return g_fake_ms += 3; }      /* every stage takes 3 ms */

void test_outcome_reports_accept_state_change_and_stage_timestamps(void) {
    char ack[384]; PumpCommandOutcome o;
    g_fake_ms = 1000; pump_set_clock(fake_clock);
    TEST_ASSERT_TRUE(pump_process_command_ex(ON_CMD, strlen(ON_CMD), NOW, 0, 1000, ack, sizeof(ack), &o));
    pump_set_clock(NULL);
    TEST_ASSERT_EQUAL_INT(PUMP_CMD_ACCEPTED, o.kind);
    TEST_ASSERT_EQUAL_STRING("cmd-0001", o.command_id);
    TEST_ASSERT_TRUE(o.has_desired && o.desired_state);
    TEST_ASSERT_FALSE(o.state_before); TEST_ASSERT_TRUE(o.state_after); TEST_ASSERT_TRUE(o.state_changed);
    TEST_ASSERT_NULL(o.reason);
    TEST_ASSERT_EQUAL_UINT32(1000, o.t_entry_ms);
    TEST_ASSERT_TRUE(o.t_parsed_ms < o.t_validated_ms && o.t_validated_ms < o.t_applied_ms && o.t_applied_ms < o.t_done_ms);
    TEST_ASSERT_TRUE(o.has_age); TEST_ASSERT_EQUAL_INT64(NOW - 1790000000LL, o.command_age_s);
    TEST_ASSERT_TRUE(strstr(ack, "\"operating_mode\":\"SIMULATION\"") != NULL);
    char want[40]; snprintf(want, sizeof(want), "\"processing_ms\":%lu", (unsigned long)(o.t_done_ms - o.t_entry_ms));
    TEST_ASSERT_TRUE(strstr(ack, want) != NULL);
}

void test_rejected_outcome_carries_the_reason_and_no_state_change(void) {
    const char* cmd = "{\"command_id\":\"cmd-x\",\"device_id\":\"esp32_station_01\",\"pump_state\":true,\"expires_at\":1790000000}";
    char ack[384]; PumpCommandOutcome o;
    TEST_ASSERT_TRUE(pump_process_command_ex(cmd, strlen(cmd), 1790000100LL, 0, 5, ack, sizeof(ack), &o));
    TEST_ASSERT_EQUAL_INT(PUMP_CMD_REJECTED, o.kind);
    TEST_ASSERT_EQUAL_STRING("expired", o.reason);
    TEST_ASSERT_FALSE(o.state_changed); TEST_ASSERT_FALSE(o.state_after);
    TEST_ASSERT_EQUAL_UINT32(0, pump_state_changes());
}

void test_duplicate_is_reported_as_duplicate_and_not_executed(void) {
    char a[384], b[384]; PumpCommandOutcome o;
    pump_process_command_ex(ON_CMD, strlen(ON_CMD), NOW, 0, 1, a, sizeof(a), &o);
    const uint32_t changes = pump_state_changes();
    TEST_ASSERT_TRUE(pump_process_command_ex(ON_CMD, strlen(ON_CMD), NOW + 5, 0, 2, b, sizeof(b), &o));
    TEST_ASSERT_EQUAL_INT(PUMP_CMD_DUPLICATE, o.kind);
    TEST_ASSERT_EQUAL_STRING(a, b);
    TEST_ASSERT_EQUAL_UINT32(changes, pump_state_changes());
}

void test_ignored_messages_have_kind_ignored(void) {
    char ack[384]; PumpCommandOutcome o;
    TEST_ASSERT_FALSE(pump_process_command_ex("garbage", 7, NOW, 0, 1, ack, sizeof(ack), &o));
    TEST_ASSERT_EQUAL_INT(PUMP_CMD_IGNORED, o.kind);
}

void test_state_change_counter_counts_commands_and_failsafe_but_not_no_ops(void) {
    char ack[384];
    TEST_ASSERT_EQUAL_UINT32(0, pump_state_changes());
    pump_process_command(ON_CMD, strlen(ON_CMD), NOW, 1000, ack, sizeof(ack));
    TEST_ASSERT_EQUAL_UINT32(1, pump_state_changes());
    const char* on2 = "{\"command_id\":\"c-on2\",\"pump_state\":true,\"expires_at\":1790000030}";
    pump_process_command(on2, strlen(on2), NOW, 1001, ack, sizeof(ack));          /* already ON: no change */
    TEST_ASSERT_EQUAL_UINT32(1, pump_state_changes());
    TEST_ASSERT_TRUE(pump_tick(1000 + PUMP_DEVICE_MAX_ON_MS));                    /* failsafe */
    TEST_ASSERT_EQUAL_UINT32(2, pump_state_changes());
    TEST_ASSERT_FALSE(pump_is_on());
}

void test_one_way_estimate_needs_sent_at_ms_and_a_valid_clock(void) {
    const char* cmd = "{\"command_id\":\"c-ow\",\"device_id\":\"esp32_station_01\",\"pump_state\":false,\"issued_at\":1790000000,\"sent_at_ms\":1790000000123}";
    char ack[384]; PumpCommandOutcome o;
    pump_process_command_ex(cmd, strlen(cmd), NOW, 1790000000187LL, 9, ack, sizeof(ack), &o);
    TEST_ASSERT_TRUE(o.has_one_way); TEST_ASSERT_EQUAL_INT64(64, o.one_way_ms_estimate);
    pump_init();
    pump_process_command_ex(cmd, strlen(cmd), 0, 0, 9, ack, sizeof(ack), &o);     /* clock not synchronised */
    TEST_ASSERT_FALSE(o.has_one_way); TEST_ASSERT_FALSE(o.has_age);
}

void test_ack_carries_the_operating_mode_derived_from_the_configuration(void) {
    char ack[384];
    pump_process_command(ON_CMD, strlen(ON_CMD), NOW, 1, ack, sizeof(ack));
    char want[64]; snprintf(want, sizeof(want), "\"operating_mode\":\"%s\"", pump_mode_label_for(ENABLE_PHYSICAL_PUMP));
    TEST_ASSERT_TRUE(strstr(ack, want) != NULL);
}

void test_existing_ack_fields_keep_their_names_and_order_for_older_backends(void) {
    char ack[384];
    pump_process_command(ON_CMD, strlen(ON_CMD), NOW, 1, ack, sizeof(ack));
    const char* prefix = "{\"command_id\":\"cmd-0001\",\"device_id\":\"esp32_station_01\",\"result\":\"accepted\",\"reason\":null,\"reported_state\":true,\"timestamp\":1790000005";
    TEST_ASSERT_EQUAL_INT(0, strncmp(ack, prefix, strlen(prefix)));
}

static void run_all(void) {
    UNITY_BEGIN();
    RUN_TEST(test_parser_reads_a_backend_command);
    RUN_TEST(test_parser_accepts_whitespace_key_order_and_unknown_keys);
    RUN_TEST(test_parser_rejects_malformed_nested_and_oversized_input);
    RUN_TEST(test_pump_state_must_be_a_boolean);
    RUN_TEST(test_valid_on_command_turns_the_pump_on_and_acknowledges);
    RUN_TEST(test_expired_on_command_is_rejected_and_the_pump_stays_off);
    RUN_TEST(test_on_is_refused_without_a_synchronised_clock);
    RUN_TEST(test_off_is_always_applied_even_expired_or_without_a_clock);
    RUN_TEST(test_invalid_pump_state_is_rejected);
    RUN_TEST(test_messages_that_cannot_or_must_not_be_answered_are_ignored);
    RUN_TEST(test_duplicate_command_id_is_answered_identically_and_acted_on_once);
    RUN_TEST(test_device_failsafe_switches_the_pump_off);
    RUN_TEST(test_failsafe_survives_the_millis_rollover);
    RUN_TEST(test_relay_is_active_high);
    RUN_TEST(test_pump_is_simulated_by_default_and_starts_off);
    RUN_TEST(test_outcome_reports_accept_state_change_and_stage_timestamps);
    RUN_TEST(test_rejected_outcome_carries_the_reason_and_no_state_change);
    RUN_TEST(test_duplicate_is_reported_as_duplicate_and_not_executed);
    RUN_TEST(test_ignored_messages_have_kind_ignored);
    RUN_TEST(test_state_change_counter_counts_commands_and_failsafe_but_not_no_ops);
    RUN_TEST(test_one_way_estimate_needs_sent_at_ms_and_a_valid_clock);
    RUN_TEST(test_ack_carries_the_operating_mode_derived_from_the_configuration);
    RUN_TEST(test_existing_ack_fields_keep_their_names_and_order_for_older_backends);
}

#ifdef ARDUINO
void setup() { delay(2000); run_all(); UNITY_END(); }
void loop() {}
#else
int main(int, char**) { run_all(); return UNITY_END(); }
#endif
