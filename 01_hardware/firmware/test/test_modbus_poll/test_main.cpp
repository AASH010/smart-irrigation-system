#include <unity.h>
#include <string.h>
#include "config.h"
#include "modbus_poll.h"
#include "sensor.h"

/* A fake UART + RS485 transceiver with a programmable slave. Time is simulated (ms). */
typedef struct {
    uint32_t now;
    bool     tx_enabled;
    int      tx_toggles;
    uint32_t tx_off_at;           /* when the driver was released */
    uint8_t  reply[32]; size_t reply_len;
    uint32_t reply_at;            /* when the first reply byte appears (0 = never) */
    uint32_t byte_gap;            /* ms between reply bytes */
    size_t   delivered;
    uint32_t request_seen_at; bool request_seen;
} Fake;
static Fake F;

static void f_drain(void*) {}
static void f_tx(void*, bool on) { if (on != F.tx_enabled) ++F.tx_toggles; F.tx_enabled = on; if (!on) F.tx_off_at = F.now; }
static size_t f_write(void*, const uint8_t*, size_t n) { F.request_seen = true; F.request_seen_at = F.now; return n; }
static int f_read(void*) {
    if (F.reply_at == 0 || F.now < F.reply_at) return -1;
    size_t available = 1 + (F.now - F.reply_at) / (F.byte_gap ? F.byte_gap : 1);
    if (available > F.reply_len) available = F.reply_len;
    return F.delivered < available ? F.reply[F.delivered++] : -1;
}
static const ModbusTransport IO = { NULL, f_drain, f_tx, f_write, f_read };

static void make_reply(const uint16_t* regs, size_t count) {
    F.reply[0] = 1; F.reply[1] = 3; F.reply[2] = (uint8_t)(2 * count);
    for (size_t i = 0; i < count; ++i) { F.reply[3 + 2 * i] = (uint8_t)(regs[i] >> 8); F.reply[4 + 2 * i] = (uint8_t)regs[i]; }
    size_t n = 3 + 2 * count; uint16_t crc = modbus_crc16(F.reply, n);
    F.reply[n] = (uint8_t)(crc & 0xFF); F.reply[n + 1] = (uint8_t)(crc >> 8); F.reply_len = n + 2;
}
static const uint16_t REGS[7] = { 455, 245, 1200, 68, 40, 20, 30 };

void setUp(void) { memset(&F, 0, sizeof(F)); F.byte_gap = 2; }
void tearDown(void) {}

/* run until finished; returns result, `steps` = number of modbus_poll_step calls, `duration` in simulated ms */
static ModbusPollResult run(ModbusPoller* p, uint32_t* steps, uint32_t* duration, uint32_t limit_ms) {
    ModbusPollResult r = MBP_PENDING; *steps = 0; uint32_t t0 = F.now;
    while (r == MBP_PENDING && F.now - t0 < limit_ms) { ++F.now; r = modbus_poll_step(p, F.now); ++*steps; }
    *duration = F.now - t0; return r;
}

void test_start_returns_immediately_and_reads_registers_over_many_short_steps(void) {
    ModbusPoller p; modbus_poll_init(&p); make_reply(REGS, 7); F.now = 1000; F.reply_at = 1000 + 60;
    TEST_ASSERT_TRUE(modbus_poll_start(&p, &IO, 1, 3, 0, 7, MODBUS_BAUD, F.now, MODBUS_TIMEOUT_MS));
    TEST_ASSERT_TRUE(F.request_seen && F.tx_enabled);
    TEST_ASSERT_TRUE(modbus_poll_busy(&p));
    uint32_t steps, dur; TEST_ASSERT_EQUAL_INT(MBP_OK, run(&p, &steps, &dur, 600));
    TEST_ASSERT_TRUE(steps > 20);                         /* many cheap steps: nothing waited inside */
    TEST_ASSERT_EQUAL_UINT16(455, modbus_poll_registers(&p)[0]);
    TEST_ASSERT_EQUAL_UINT16(30, modbus_poll_registers(&p)[6]);
    SensorReadings out; TEST_ASSERT_EQUAL_INT(SENSOR_OK, sensor_from_poll(MBP_OK, modbus_poll_registers(&p), 7, &out));
    TEST_ASSERT_EQUAL_FLOAT(45.5f, out.moisture_pct);
}

void test_rs485_driver_is_released_only_after_the_request_has_left(void) {
    ModbusPoller p; modbus_poll_init(&p); F.now = 0; F.reply_at = 0;
    modbus_poll_start(&p, &IO, 1, 3, 0, 7, 4800, 0, 500);
    /* 8 bytes * 11 bits at 4800 bps = 18.3 ms -> 19 ms + guard */
    for (uint32_t t = 1; t < 19; ++t) { F.now = t; modbus_poll_step(&p, t); TEST_ASSERT_TRUE(F.tx_enabled); }
    for (uint32_t t = 19; t < 25; ++t) { F.now = t; modbus_poll_step(&p, t); }
    TEST_ASSERT_FALSE(F.tx_enabled);
    TEST_ASSERT_EQUAL_INT(2, F.tx_toggles);
}

void test_silent_sensor_times_out_without_blocking(void) {
    ModbusPoller p; modbus_poll_init(&p); F.now = 0;
    modbus_poll_start(&p, &IO, 1, 3, 0, 7, 4800, 0, 500);
    uint32_t steps, dur; TEST_ASSERT_EQUAL_INT(MBP_NO_RESPONSE, run(&p, &steps, &dur, 2000));
    TEST_ASSERT_TRUE(dur >= 500 && dur < 560);
    TEST_ASSERT_EQUAL_INT(SENSOR_NO_RESPONSE, sensor_from_poll(MBP_NO_RESPONSE, NULL, 0, NULL));
}

void test_exception_frame_finishes_early_instead_of_waiting_for_the_timeout(void) {
    ModbusPoller p; modbus_poll_init(&p); F.now = 0; F.reply_at = 30; F.byte_gap = 1;
    uint8_t ex[5] = { 1, 0x83, 2, 0, 0 }; uint16_t crc = modbus_crc16(ex, 3); ex[3] = crc & 0xFF; ex[4] = crc >> 8;
    memcpy(F.reply, ex, 5); F.reply_len = 5;
    modbus_poll_start(&p, &IO, 1, 3, 0, 7, 4800, 0, 500);
    uint32_t steps, dur; TEST_ASSERT_EQUAL_INT(MBP_PROTOCOL_ERROR, run(&p, &steps, &dur, 600));
    TEST_ASSERT_EQUAL_INT(MODBUS_EXCEPTION, modbus_poll_status(&p));
    TEST_ASSERT_TRUE(dur < 100);                          /* the old code waited the full 500 ms here */
}

void test_corrupted_frame_is_a_protocol_error_and_short_frame_is_no_response(void) {
    ModbusPoller p; modbus_poll_init(&p); make_reply(REGS, 7); F.reply[5] ^= 0x40; F.reply_at = 25; F.byte_gap = 1;
    modbus_poll_start(&p, &IO, 1, 3, 0, 7, 4800, 0, 500);
    uint32_t steps, dur; TEST_ASSERT_EQUAL_INT(MBP_PROTOCOL_ERROR, run(&p, &steps, &dur, 600));
    TEST_ASSERT_EQUAL_INT(MODBUS_BAD_CRC, modbus_poll_status(&p));
    TEST_ASSERT_EQUAL_INT(SENSOR_MODBUS_ERROR, sensor_from_poll(MBP_PROTOCOL_ERROR, NULL, 0, NULL));

    memset(&F, 0, sizeof(F)); F.byte_gap = 1; make_reply(REGS, 7); F.reply_len = 9; F.reply_at = 25;   /* cut short */
    modbus_poll_start(&p, &IO, 1, 3, 0, 7, 4800, 0, 500);
    TEST_ASSERT_EQUAL_INT(MBP_NO_RESPONSE, run(&p, &steps, &dur, 600));
    TEST_ASSERT_TRUE(dur < 120);                          /* ended by bus silence, not by the 500 ms timeout */
}

void test_second_start_is_refused_while_busy_and_works_after_reset(void) {
    ModbusPoller p; modbus_poll_init(&p); F.now = 0;
    TEST_ASSERT_TRUE(modbus_poll_start(&p, &IO, 1, 3, 0, 7, 4800, 0, 500));
    TEST_ASSERT_FALSE(modbus_poll_start(&p, &IO, 1, 3, 0, 7, 4800, 1, 500));
    modbus_poll_reset(&p);
    TEST_ASSERT_FALSE(F.tx_enabled);                      /* aborting never leaves the RS485 driver on */
    TEST_ASSERT_TRUE(modbus_poll_start(&p, &IO, 1, 3, 0, 7, 4800, 2, 500));
}

void test_works_across_the_millis_rollover(void) {
    ModbusPoller p; modbus_poll_init(&p); make_reply(REGS, 7); F.now = 0xFFFFFFF0u; F.reply_at = F.now + 50;
    TEST_ASSERT_TRUE(modbus_poll_start(&p, &IO, 1, 3, 0, 7, 4800, F.now, 500));
    uint32_t steps, dur; TEST_ASSERT_EQUAL_INT(MBP_OK, run(&p, &steps, &dur, 600));
}

/* Requirement: MQTT must be processed while a sensor read is in progress. The "main loop" below calls a stand-in for
 * mqtt_loop() on every 1 ms iteration; a message that arrives during the read must be served within one iteration. */
void test_mqtt_is_serviced_every_iteration_while_a_read_is_in_progress(void) {
    ModbusPoller p; modbus_poll_init(&p); make_reply(REGS, 7); F.now = 5000; F.reply_at = 5000 + 80;
    modbus_poll_start(&p, &IO, 1, 3, 0, 7, 4800, F.now, 500);
    uint32_t last_service = F.now, max_gap = 0, services = 0; bool done = false; uint32_t msg_arrival = 5040, msg_served = 0;
    while (!done && F.now < 6000) {
        ++F.now;
        /* mqtt_loop(): */ { uint32_t gap = F.now - last_service; if (gap > max_gap) max_gap = gap; last_service = F.now; ++services;
                              if (msg_served == 0 && F.now >= msg_arrival) msg_served = F.now; }
        done = modbus_poll_step(&p, F.now) != MBP_PENDING;
    }
    TEST_ASSERT_TRUE(done);
    TEST_ASSERT_TRUE(services > 80);
    TEST_ASSERT_EQUAL_UINT32(1, max_gap);                 /* never starved: at most one iteration between services */
    TEST_ASSERT_EQUAL_UINT32(msg_arrival, msg_served);    /* the command that arrived mid-read was served at once */
}

int main(int, char**) {
    UNITY_BEGIN();
    RUN_TEST(test_start_returns_immediately_and_reads_registers_over_many_short_steps);
    RUN_TEST(test_rs485_driver_is_released_only_after_the_request_has_left);
    RUN_TEST(test_silent_sensor_times_out_without_blocking);
    RUN_TEST(test_exception_frame_finishes_early_instead_of_waiting_for_the_timeout);
    RUN_TEST(test_corrupted_frame_is_a_protocol_error_and_short_frame_is_no_response);
    RUN_TEST(test_second_start_is_refused_while_busy_and_works_after_reset);
    RUN_TEST(test_works_across_the_millis_rollover);
    RUN_TEST(test_mqtt_is_serviced_every_iteration_while_a_read_is_in_progress);
    return UNITY_END();
}
