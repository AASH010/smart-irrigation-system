#include <unity.h>
#include <string.h>
#include "modbus_rtu.h"

#ifdef ARDUINO
#include <Arduino.h>
#endif

void setUp(void) {}
void tearDown(void) {}

/* Vectors computed independently of the firmware (separate CRC16/Modbus implementation). */
static const uint8_t RESPONSE_7[] = {0x01,0x03,0x0E,0x01,0xC7,0x00,0xF5,0x04,0xB0,0x00,0x44,0x00,0x28,0x00,0x14,0x00,0x1E,0x27,0x41};
static const uint8_t EXCEPTION_FRAME[] = {0x01,0x83,0x02,0xC0,0xF1};

void test_crc_matches_known_values(void) {
    const uint8_t req[] = {0x01,0x03,0x00,0x00,0x00,0x01};
    TEST_ASSERT_EQUAL_UINT16(0x0A84, modbus_crc16(req, sizeof(req)));      /* sent as 84 0A */
    TEST_ASSERT_EQUAL_UINT16(0xFFFF, modbus_crc16(NULL, 0));
}

void test_request_frame_is_built_correctly(void) {
    uint8_t out[8];
    TEST_ASSERT_EQUAL_INT(8, modbus_build_read_request(1, 0x03, 0x0000, 1, out, sizeof(out)));
    const uint8_t expected1[] = {0x01,0x03,0x00,0x00,0x00,0x01,0x84,0x0A};
    TEST_ASSERT_EQUAL_UINT8_ARRAY(expected1, out, 8);

    modbus_build_read_request(1, 0x03, 0x0000, 7, out, sizeof(out));
    const uint8_t expected7[] = {0x01,0x03,0x00,0x00,0x00,0x07,0x04,0x08};
    TEST_ASSERT_EQUAL_UINT8_ARRAY(expected7, out, 8);

    TEST_ASSERT_EQUAL_INT(0, modbus_build_read_request(1, 0x03, 0, 7, out, 7));   /* buffer too small */
    TEST_ASSERT_EQUAL_INT(19, modbus_expected_response_length(7));
}

void test_valid_response_yields_the_registers(void) {
    uint16_t regs[7] = {0};
    TEST_ASSERT_EQUAL_INT(MODBUS_OK, modbus_parse_read_response(RESPONSE_7, sizeof(RESPONSE_7), 1, 0x03, 7, regs));
    TEST_ASSERT_EQUAL_UINT16(455, regs[0]);
    TEST_ASSERT_EQUAL_UINT16(245, regs[1]);
    TEST_ASSERT_EQUAL_UINT16(1200, regs[2]);
    TEST_ASSERT_EQUAL_UINT16(68, regs[3]);
    TEST_ASSERT_EQUAL_UINT16(40, regs[4]);
    TEST_ASSERT_EQUAL_UINT16(20, regs[5]);
    TEST_ASSERT_EQUAL_UINT16(30, regs[6]);
}

void test_corrupted_or_wrong_frames_are_rejected(void) {
    uint16_t regs[7];
    uint8_t bad[sizeof(RESPONSE_7)];

    memcpy(bad, RESPONSE_7, sizeof(bad)); bad[5] ^= 0x01;                              /* flipped data bit */
    TEST_ASSERT_EQUAL_INT(MODBUS_BAD_CRC, modbus_parse_read_response(bad, sizeof(bad), 1, 0x03, 7, regs));

    memcpy(bad, RESPONSE_7, sizeof(bad)); bad[sizeof(bad) - 1] ^= 0xFF;               /* bad CRC byte */
    TEST_ASSERT_EQUAL_INT(MODBUS_BAD_CRC, modbus_parse_read_response(bad, sizeof(bad), 1, 0x03, 7, regs));

    TEST_ASSERT_EQUAL_INT(MODBUS_TOO_SHORT, modbus_parse_read_response(RESPONSE_7, 10, 1, 0x03, 7, regs));
    TEST_ASSERT_EQUAL_INT(MODBUS_TOO_SHORT, modbus_parse_read_response(RESPONSE_7, 3, 1, 0x03, 7, regs));
    TEST_ASSERT_EQUAL_INT(MODBUS_WRONG_SLAVE, modbus_parse_read_response(RESPONSE_7, sizeof(RESPONSE_7), 2, 0x03, 7, regs));
    TEST_ASSERT_EQUAL_INT(MODBUS_BAD_FUNCTION, modbus_parse_read_response(RESPONSE_7, sizeof(RESPONSE_7), 1, 0x04, 7, regs));
    TEST_ASSERT_EQUAL_INT(MODBUS_BAD_LENGTH, modbus_parse_read_response(RESPONSE_7, sizeof(RESPONSE_7), 1, 0x03, 6, regs));
    TEST_ASSERT_EQUAL_INT(MODBUS_BAD_ARGUMENT, modbus_parse_read_response(NULL, 19, 1, 0x03, 7, regs));
}

void test_exception_response_is_reported(void) {
    uint16_t regs[7];
    TEST_ASSERT_EQUAL_INT(MODBUS_EXCEPTION, modbus_parse_read_response(EXCEPTION_FRAME, sizeof(EXCEPTION_FRAME), 1, 0x03, 7, regs));
    uint8_t bad[sizeof(EXCEPTION_FRAME)];
    memcpy(bad, EXCEPTION_FRAME, sizeof(bad)); bad[3] ^= 0x01;
    TEST_ASSERT_EQUAL_INT(MODBUS_BAD_CRC, modbus_parse_read_response(bad, sizeof(bad), 1, 0x03, 7, regs));
}

static void run_all(void) {
    UNITY_BEGIN();
    RUN_TEST(test_crc_matches_known_values);
    RUN_TEST(test_request_frame_is_built_correctly);
    RUN_TEST(test_valid_response_yields_the_registers);
    RUN_TEST(test_corrupted_or_wrong_frames_are_rejected);
    RUN_TEST(test_exception_response_is_reported);
}

#ifdef ARDUINO
void setup() { delay(2000); run_all(); UNITY_END(); }
void loop() {}
#else
int main(int, char**) { run_all(); return UNITY_END(); }
#endif
