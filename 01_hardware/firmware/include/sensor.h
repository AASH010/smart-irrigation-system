#pragma once
/* Sensor data structure and the SN-3002-TR-ECTH reading interface. */

#include <stddef.h>
#include <stdint.h>

#include "modbus_poll.h"

typedef struct {
    float    moisture_pct;     /* 0-100 %        */
    float    temperature_c;    /* -40..80 degC   */
    float    ph;               /* 0-14 (full pH scale) */
    bool     has_ec;           /* false -> sent as null, never as 0 */
    uint16_t ec_us_cm;         /* uS/cm, exactly as the sensor reports it (not divided by 10) */
    bool     has_n;
    uint16_t nitrogen_mg_kg;
    bool     has_p;
    uint16_t phosphorus_mg_kg;
    bool     has_k;
    uint16_t potassium_mg_kg;
} SensorReadings;

typedef enum {
    SENSOR_OK = 0,
    SENSOR_BAD_ARGUMENT,
    SENSOR_BAD_COUNT,
    SENSOR_OUT_OF_RANGE,   /* decoded, but outside the schema limits: do not publish */
    SENSOR_NO_RESPONSE,
    SENSOR_MODBUS_ERROR,
    SENSOR_PENDING         /* sensor_poll(): the read is still in progress (never returned by sensor_read()) */
} SensorStatus;

/* Pure: converts the raw registers (map in config.h) into physical units and checks the schema limits. */
SensorStatus sensor_decode(const uint16_t* registers, size_t count, SensorReadings* out);

const char* sensor_status_name(SensorStatus status);

/* May real-sensor readings be published? False until SENSOR_REGISTER_MAP_VERIFIED is set. */
bool sensor_map_is_verified(void);

/* Pure: turns a finished Modbus poll into a sensor result (registers are decoded and range-checked). */
SensorStatus sensor_from_poll(ModbusPollResult result, const uint16_t* registers, size_t count, SensorReadings* out);

/* Hardware access (ESP32 only). */
void         sensor_begin(void);

/* NON-BLOCKING read: sensor_poll_start() sends the request and returns at once; call sensor_poll() from every loop()
 * iteration until it stops returning SENSOR_PENDING. MQTT keeps being served in between. */
bool         sensor_poll_start(uint32_t now_ms);   /* false when a read is already running */
bool         sensor_poll_busy(void);
SensorStatus sensor_poll(uint32_t now_ms, SensorReadings* out);

/* Blocking convenience wrapper (bench use only: it stalls loop() for the duration of the read). */
SensorStatus sensor_read(SensorReadings* out);
