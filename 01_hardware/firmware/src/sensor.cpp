#include "sensor.h"

#include <math.h>
#include <string.h>

#include "config.h"
#include "modbus_rtu.h"

static bool within(float value, float low, float high) {
    return value >= low && value <= high;   /* false for NaN */
}

SensorStatus sensor_decode(const uint16_t* registers, size_t count, SensorReadings* out) {
    if (registers == NULL || out == NULL) return SENSOR_BAD_ARGUMENT;
    if (count < SENSOR_REG_COUNT) return SENSOR_BAD_COUNT;

    memset(out, 0, sizeof(*out));

    out->moisture_pct  = registers[SENSOR_REG_MOISTURE] / SCALE_MOISTURE_DIVISOR;
    out->temperature_c = (int16_t)registers[SENSOR_REG_TEMPERATURE] / SCALE_TEMPERATURE_DIVISOR;  /* may be negative */
    out->ph            = registers[SENSOR_REG_PH] / SCALE_PH_DIVISOR;

    out->has_ec = SENSOR_HAS_EC != 0;
    if (out->has_ec) out->ec_us_cm = registers[SENSOR_REG_EC];

    out->has_n = out->has_p = out->has_k = (SENSOR_HAS_NPK != 0);
    if (SENSOR_HAS_NPK) {
        out->nitrogen_mg_kg   = registers[SENSOR_REG_NITROGEN];
        out->phosphorus_mg_kg = registers[SENSOR_REG_PHOSPHORUS];
        out->potassium_mg_kg  = registers[SENSOR_REG_POTASSIUM];
    }

    bool ok = within(out->moisture_pct, LIMIT_MOISTURE_MIN, LIMIT_MOISTURE_MAX)
           && within(out->temperature_c, LIMIT_TEMPERATURE_MIN, LIMIT_TEMPERATURE_MAX)
           && within(out->ph, LIMIT_PH_MIN, LIMIT_PH_MAX)
           && (!out->has_ec || out->ec_us_cm <= LIMIT_EC_MAX)
           && (!out->has_n || out->nitrogen_mg_kg <= LIMIT_NPK_MAX)
           && (!out->has_p || out->phosphorus_mg_kg <= LIMIT_NPK_MAX)
           && (!out->has_k || out->potassium_mg_kg <= LIMIT_NPK_MAX);

    return ok ? SENSOR_OK : SENSOR_OUT_OF_RANGE;
}

const char* sensor_status_name(SensorStatus status) {
    switch (status) {
        case SENSOR_OK:           return "ok";
        case SENSOR_BAD_ARGUMENT: return "bad argument";
        case SENSOR_BAD_COUNT:    return "too few registers";
        case SENSOR_OUT_OF_RANGE: return "value out of range";
        case SENSOR_NO_RESPONSE:  return "no response";
        case SENSOR_PENDING:      return "reading";
        default:                  return "modbus error";
    }
}

SensorStatus sensor_from_poll(ModbusPollResult result, const uint16_t* registers, size_t count, SensorReadings* out) {
    switch (result) {
        case MBP_PENDING:        return SENSOR_PENDING;
        case MBP_OK:             return sensor_decode(registers, count, out);
        case MBP_NO_RESPONSE:    return SENSOR_NO_RESPONSE;
        default:                 return SENSOR_MODBUS_ERROR;
    }
}

bool sensor_map_is_verified(void) {
#if SENSOR_SIMULATION
    return true;   /* simulated data never claims to come from the register map */
#else
    return SENSOR_REGISTER_MAP_VERIFIED != 0;
#endif
}

#ifdef ARDUINO
#include <Arduino.h>

void sensor_begin(void) {
    pinMode(PIN_RS485_DE_RE, OUTPUT);
    digitalWrite(PIN_RS485_DE_RE, LOW);   /* receive */
    Serial2.begin(MODBUS_BAUD, SERIAL_8N1, PIN_RS485_RX, PIN_RS485_TX);
}

#if SENSOR_SIMULATION
static bool g_sim_busy = false;

static SensorStatus sim_read(SensorReadings* out) {
    /* Slow, smooth, plausible values so the whole chain can be tested without the sensor. */
    const float t = millis() / 1000.0f;
    uint16_t regs[SENSOR_REG_COUNT] = {0};
    regs[SENSOR_REG_MOISTURE]    = (uint16_t)(450 + 150 * sinf(t / 60.0f));   /* 30.0 .. 60.0 % */
    regs[SENSOR_REG_TEMPERATURE] = (uint16_t)(int16_t)(250 + 20 * sinf(t / 90.0f));
    regs[SENSOR_REG_EC]          = 1200;
    regs[SENSOR_REG_PH]          = 68;
    regs[SENSOR_REG_NITROGEN]    = 40;
    regs[SENSOR_REG_PHOSPHORUS]  = 20;
    regs[SENSOR_REG_POTASSIUM]   = 30;
    return sensor_decode(regs, SENSOR_REG_COUNT, out);
}

bool sensor_poll_start(uint32_t) { if (g_sim_busy) return false; g_sim_busy = true; return true; }
bool sensor_poll_busy(void) { return g_sim_busy; }
SensorStatus sensor_poll(uint32_t, SensorReadings* out) {
    if (!g_sim_busy) return SENSOR_PENDING;
    g_sim_busy = false;                    /* the simulated sensor answers instantly */
    return sim_read(out);
}
SensorStatus sensor_read(SensorReadings* out) { return sim_read(out); }
#else
static ModbusPoller g_poller;   /* static storage: zero-initialised = idle */

static void tp_drain(void*)                     { while (Serial2.available()) Serial2.read(); }
static void tp_transmit(void*, bool transmit)   { digitalWrite(PIN_RS485_DE_RE, transmit ? HIGH : LOW); }
static size_t tp_write(void*, const uint8_t* d, size_t n) { return Serial2.write(d, n); }   /* buffered: does not wait for the wire */
static int  tp_read(void*)                      { return Serial2.available() ? Serial2.read() : -1; }

static const ModbusTransport k_transport = { NULL, tp_drain, tp_transmit, tp_write, tp_read };

bool sensor_poll_start(uint32_t now_ms) {
    return modbus_poll_start(&g_poller, &k_transport, MODBUS_SLAVE_ID, MODBUS_FUNCTION_READ_HOLDING, SENSOR_REG_START,
                             SENSOR_REG_COUNT, MODBUS_BAUD, now_ms, MODBUS_TIMEOUT_MS);
}

bool sensor_poll_busy(void) { return modbus_poll_busy(&g_poller); }

SensorStatus sensor_poll(uint32_t now_ms, SensorReadings* out) {
    const ModbusPollResult r = modbus_poll_step(&g_poller, now_ms);
    if (r == MBP_PENDING) return SENSOR_PENDING;

    if (r == MBP_PROTOCOL_ERROR) Serial.printf("[SENSOR] Modbus: %s\n", modbus_status_name(modbus_poll_status(&g_poller)));
#if SENSOR_DUMP_RAW
    if (r == MBP_OK) {
        Serial.print("[SENSOR] raw registers:");
        for (size_t i = 0; i < SENSOR_REG_COUNT; ++i) Serial.printf(" %u", modbus_poll_registers(&g_poller)[i]);
        Serial.println();
    }
#endif
    const SensorStatus status = sensor_from_poll(r, modbus_poll_registers(&g_poller), SENSOR_REG_COUNT, out);
    modbus_poll_reset(&g_poller);
    return status;
}

SensorStatus sensor_read(SensorReadings* out) {
    if (!sensor_poll_start(millis())) return SENSOR_MODBUS_ERROR;
    for (;;) {
        const SensorStatus s = sensor_poll(millis(), out);
        if (s != SENSOR_PENDING) return s;
        delay(1);
    }
}
#endif  /* SENSOR_SIMULATION */
#endif  /* ARDUINO */
