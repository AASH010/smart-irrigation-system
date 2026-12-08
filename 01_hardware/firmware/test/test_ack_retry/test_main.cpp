#include <unity.h>
#include <string.h>
#include "ack_retry.h"
#include "config.h"

static int g_calls; static bool g_ok; static char g_last[400];
static bool fake_publish(const char* json) { ++g_calls; strncpy(g_last, json, sizeof(g_last) - 1); return g_ok; }

void setUp(void) { ack_retry_init(); g_calls = 0; g_ok = true; g_last[0] = 0; }
void tearDown(void) {}

void test_successful_first_publish_queues_nothing(void) {
    AckEvent e;
    TEST_ASSERT_TRUE(ack_retry_submit("c1", "{\"a\":1}", 1000, fake_publish, &e));
    TEST_ASSERT_EQUAL_INT(ACK_EVENT_PUBLISHED, e.kind);
    TEST_ASSERT_EQUAL_UINT(0, ack_retry_pending());
    TEST_ASSERT_FALSE(ack_retry_poll(5000, true, fake_publish, &e));
    TEST_ASSERT_EQUAL_INT(1, g_calls);
}

void test_failed_publish_is_retried_until_it_succeeds(void) {
    AckEvent e; g_ok = false;
    TEST_ASSERT_FALSE(ack_retry_submit("c1", "{\"a\":1}", 1000, fake_publish, &e));
    TEST_ASSERT_EQUAL_INT(ACK_EVENT_RETRY_SCHEDULED, e.kind);
    TEST_ASSERT_EQUAL_UINT(1, ack_retry_pending());
    TEST_ASSERT_FALSE(ack_retry_poll(1000 + PUMP_ACK_RETRY_INTERVAL_MS - 1, true, fake_publish, &e));   /* not due yet */
    TEST_ASSERT_TRUE(ack_retry_poll(1000 + PUMP_ACK_RETRY_INTERVAL_MS, true, fake_publish, &e));
    TEST_ASSERT_EQUAL_INT(ACK_EVENT_RETRY_FAILED, e.kind);
    TEST_ASSERT_EQUAL_UINT8(2, e.attempt);
    g_ok = true;
    TEST_ASSERT_TRUE(ack_retry_poll(1000 + 2 * PUMP_ACK_RETRY_INTERVAL_MS, true, fake_publish, &e));
    TEST_ASSERT_EQUAL_INT(ACK_EVENT_RETRY_PUBLISHED, e.kind);
    TEST_ASSERT_EQUAL_UINT8(3, e.attempt);
    TEST_ASSERT_EQUAL_UINT(0, ack_retry_pending());
    TEST_ASSERT_EQUAL_STRING("{\"a\":1}", g_last);
}

void test_waiting_while_mqtt_is_down_does_not_consume_attempts(void) {
    AckEvent e; g_ok = false;
    ack_retry_submit("c1", "{}", 0, fake_publish, &e);
    for (uint32_t t = 1000; t < 10000; t += 500) TEST_ASSERT_FALSE(ack_retry_poll(t, false, fake_publish, &e));
    TEST_ASSERT_EQUAL_INT(1, g_calls);                                        /* only the first attempt happened */
    g_ok = true;
    TEST_ASSERT_TRUE(ack_retry_poll(10000, true, fake_publish, &e));          /* reconnected: delivered at once */
    TEST_ASSERT_EQUAL_INT(ACK_EVENT_RETRY_PUBLISHED, e.kind);
}

void test_gives_up_after_the_attempt_limit(void) {
    AckEvent e; g_ok = false;
    ack_retry_submit("c1", "{}", 0, fake_publish, &e);
    uint32_t t = 0; bool gave_up = false;
    for (int i = 0; i < 20 && !gave_up; ++i) {
        t += PUMP_ACK_RETRY_INTERVAL_MS;
        if (ack_retry_poll(t, true, fake_publish, &e) && e.kind == ACK_EVENT_GAVE_UP) gave_up = true;
    }
    TEST_ASSERT_TRUE(gave_up);
    TEST_ASSERT_EQUAL_INT(PUMP_ACK_MAX_ATTEMPTS, g_calls);
    TEST_ASSERT_EQUAL_UINT(0, ack_retry_pending());
}

void test_gives_up_when_the_time_window_is_over(void) {
    AckEvent e; g_ok = false;
    ack_retry_submit("c1", "{}", 0, fake_publish, &e);
    TEST_ASSERT_TRUE(ack_retry_poll(PUMP_ACK_RETRY_WINDOW_MS + 1, false, fake_publish, &e));
    TEST_ASSERT_EQUAL_INT(ACK_EVENT_GAVE_UP, e.kind);
}

void test_cancel_removes_a_pending_copy_and_new_submit_replaces_it(void) {
    AckEvent e; g_ok = false;
    ack_retry_submit("c1", "{\"v\":1}", 0, fake_publish, &e);
    ack_retry_submit("c1", "{\"v\":2}", 10, fake_publish, &e);
    TEST_ASSERT_EQUAL_UINT(1, ack_retry_pending());
    ack_retry_cancel("c1");
    TEST_ASSERT_EQUAL_UINT(0, ack_retry_pending());
}

void test_full_queue_replaces_the_oldest_and_millis_rollover_is_safe(void) {
    AckEvent e; g_ok = false;
    const uint32_t start = 0xFFFFFF00u;
    for (int i = 0; i < ACK_RETRY_SLOTS; ++i) { char id[8]; snprintf(id, sizeof(id), "c%d", i); ack_retry_submit(id, "{}", start + i, fake_publish, &e); }
    ack_retry_submit("new", "{}", start + 10, fake_publish, &e);
    TEST_ASSERT_EQUAL_INT(ACK_EVENT_DROPPED_FULL, e.kind);
    TEST_ASSERT_EQUAL_UINT(ACK_RETRY_SLOTS, ack_retry_pending());
    g_ok = true;
    TEST_ASSERT_TRUE(ack_retry_poll((uint32_t)(start + PUMP_ACK_RETRY_INTERVAL_MS + 50), true, fake_publish, &e));   /* wrapped past 0 */
    TEST_ASSERT_EQUAL_INT(ACK_EVENT_RETRY_PUBLISHED, e.kind);
}

int main(int, char**) {
    UNITY_BEGIN();
    RUN_TEST(test_successful_first_publish_queues_nothing);
    RUN_TEST(test_failed_publish_is_retried_until_it_succeeds);
    RUN_TEST(test_waiting_while_mqtt_is_down_does_not_consume_attempts);
    RUN_TEST(test_gives_up_after_the_attempt_limit);
    RUN_TEST(test_gives_up_when_the_time_window_is_over);
    RUN_TEST(test_cancel_removes_a_pending_copy_and_new_submit_replaces_it);
    RUN_TEST(test_full_queue_replaces_the_oldest_and_millis_rollover_is_safe);
    return UNITY_END();
}
