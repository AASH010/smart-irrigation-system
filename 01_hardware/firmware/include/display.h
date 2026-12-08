#pragma once
/*
 * OLED 128x32 (I2C): sensor readings, system status and - always - the pump state and operating mode.
 *
 * The screen has room for four 5x8 lines, so the two LOWER lines are fixed and the two upper lines alternate between
 * two pages every DISPLAY_PAGE_MS:
 *
 *   page 0                         page 1
 *   M:45.5% T:24.5C                N:40 P:20 K:30          (or NPK:--, REG MAP UNVERIFIED)
 *   pH:6.8 EC:1200                 CMD: ACCEPTED ON        (last pump event)
 *   PUMP: ON  W+ M+ T+             PUMP: ON  W+ M+ T+      <- logical pump state, always visible
 *   MODE: SIMULATION               MODE: SIMULATION        <- derived from ENABLE_PHYSICAL_PUMP, always visible
 *
 * The mode text is NOT stored in DisplayState: it comes from pump_mode_name(), i.e. from the firmware configuration.
 */

#include "config.h"
#include "sensor.h"

typedef struct {
    SensorReadings readings;
    bool           have_readings;   /* at least one valid reading exists */
    bool           sensor_ok;       /* the last read succeeded */
    const char*    sensor_error;    /* short text when !sensor_ok, may be NULL */
    bool           map_verified;    /* SENSOR_REGISTER_MAP_VERIFIED (or simulation) */
    bool           wifi_ok;
    bool           mqtt_ok;
    bool           time_ok;
    bool           pump_on;         /* logical pump state, copied from pump_is_on() at every redraw */
    uint8_t        page;            /* 0 or 1: which pair of sensor lines is shown (odd numbers = page 1) */
    char           pump_event[DISPLAY_COLUMNS + 1];   /* last pump event, e.g. "ACCEPTED ON"; empty = none yet */
} DisplayState;

/* Pure: fills 4 lines of at most DISPLAY_COLUMNS characters (so it can be unit-tested). Uses pump_mode_name(). */
void display_format(const DisplayState* state, char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1]);

/* Pure: same, with an explicit mode label (lets tests render the PHYSICAL screen without rebuilding the firmware). */
void display_format_with_mode(const DisplayState* state, const char* mode_label,
                              char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1]);

/* ESP32 only */
void display_begin(void);
void display_update(const DisplayState* state);
