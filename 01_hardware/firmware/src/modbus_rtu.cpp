#include "modbus_rtu.h"

uint16_t modbus_crc16(const uint8_t* data, size_t length) {
    uint16_t crc = 0xFFFF;
    for (size_t i = 0; i < length; ++i) {
        crc ^= data[i];
        for (int bit = 0; bit < 8; ++bit) {
            if (crc & 1) crc = (uint16_t)((crc >> 1) ^ 0xA001);
            else         crc = (uint16_t)(crc >> 1);
        }
    }
    return crc;
}

size_t modbus_build_read_request(uint8_t slave, uint8_t function, uint16_t start,
                                 uint16_t count, uint8_t* out, size_t capacity) {
    if (out == NULL || capacity < 8) return 0;
    out[0] = slave;
    out[1] = function;
    out[2] = (uint8_t)(start >> 8);
    out[3] = (uint8_t)(start & 0xFF);
    out[4] = (uint8_t)(count >> 8);
    out[5] = (uint8_t)(count & 0xFF);
    uint16_t crc = modbus_crc16(out, 6);
    out[6] = (uint8_t)(crc & 0xFF);   /* Modbus sends the CRC low byte first */
    out[7] = (uint8_t)(crc >> 8);
    return 8;
}

size_t modbus_expected_response_length(uint16_t count) {
    return (size_t)5 + (size_t)2 * count;   /* slave, function, byte count, data, CRC(2) */
}

ModbusStatus modbus_parse_read_response(const uint8_t* frame, size_t length, uint8_t slave,
                                        uint8_t function, uint16_t count, uint16_t* registers) {
    if (frame == NULL || registers == NULL || count == 0) return MODBUS_BAD_ARGUMENT;
    if (length < 5) return MODBUS_TOO_SHORT;
    if (frame[0] != slave) return MODBUS_WRONG_SLAVE;

    if (frame[1] == (uint8_t)(function | 0x80)) {            /* exception response: 5 bytes */
        uint16_t crc = modbus_crc16(frame, 3);
        if (frame[3] != (crc & 0xFF) || frame[4] != (crc >> 8)) return MODBUS_BAD_CRC;
        return MODBUS_EXCEPTION;
    }

    if (frame[1] != function) return MODBUS_BAD_FUNCTION;

    size_t expected = modbus_expected_response_length(count);
    if (length < expected) return MODBUS_TOO_SHORT;
    if (frame[2] != (uint8_t)(2 * count)) return MODBUS_BAD_LENGTH;

    uint16_t crc = modbus_crc16(frame, expected - 2);
    if (frame[expected - 2] != (crc & 0xFF) || frame[expected - 1] != (crc >> 8)) return MODBUS_BAD_CRC;

    for (uint16_t i = 0; i < count; ++i) {
        registers[i] = (uint16_t)((frame[3 + 2 * i] << 8) | frame[4 + 2 * i]);
    }
    return MODBUS_OK;
}

const char* modbus_status_name(ModbusStatus status) {
    switch (status) {
        case MODBUS_OK:           return "ok";
        case MODBUS_TOO_SHORT:    return "no/short response";
        case MODBUS_WRONG_SLAVE:  return "wrong slave id";
        case MODBUS_BAD_FUNCTION: return "wrong function";
        case MODBUS_EXCEPTION:    return "device exception";
        case MODBUS_BAD_LENGTH:   return "bad length";
        case MODBUS_BAD_CRC:      return "bad CRC";
        default:                  return "bad argument";
    }
}
