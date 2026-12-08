#pragma once
/* Modbus RTU framing: CRC16, "read holding registers" request and response parsing. Pure logic. */

#include <stddef.h>
#include <stdint.h>

typedef enum {
    MODBUS_OK = 0,
    MODBUS_TOO_SHORT,
    MODBUS_WRONG_SLAVE,
    MODBUS_BAD_FUNCTION,
    MODBUS_EXCEPTION,      /* the device answered with an error code */
    MODBUS_BAD_LENGTH,
    MODBUS_BAD_CRC,
    MODBUS_BAD_ARGUMENT
} ModbusStatus;

uint16_t modbus_crc16(const uint8_t* data, size_t length);

/* Builds an 8-byte request. Returns its length, or 0 when the buffer is too small. */
size_t modbus_build_read_request(uint8_t slave, uint8_t function, uint16_t start,
                                 uint16_t count, uint8_t* out, size_t capacity);

/* Number of bytes a normal response to a read of `count` registers has. */
size_t modbus_expected_response_length(uint16_t count);

/* Validates a response frame and extracts `count` big-endian registers. */
ModbusStatus modbus_parse_read_response(const uint8_t* frame, size_t length, uint8_t slave,
                                        uint8_t function, uint16_t count, uint16_t* registers);

const char* modbus_status_name(ModbusStatus status);
