#include "display.h"

#include <stdio.h>
#include <string.h>

#include "pump.h"

static void put(char* line, const char* text) {
    strncpy(line, text, DISPLAY_COLUMNS);
    line[DISPLAY_COLUMNS] = '\0';
}

void display_format_with_mode(const DisplayState* s, const char* mode_label,
                              char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1]) {
    char text[64];
    for (int i = 0; i < DISPLAY_LINES; ++i) lines[i][0] = '\0';

    const bool page1 = (s->page & 1) != 0;

    if (!page1) {
        if (s->have_readings) {
            const SensorReadings* r = &s->readings;
            snprintf(text, sizeof(text), "M:%.1f%% T:%.1fC", (double)r->moisture_pct, (double)r->temperature_c);
            put(lines[0], text);
            if (r->has_ec) snprintf(text, sizeof(text), "pH:%.1f EC:%u", (double)r->ph, (unsigned)r->ec_us_cm);
            else           snprintf(text, sizeof(text), "pH:%.1f EC:--", (double)r->ph);
            put(lines[1], text);
        } else {
            put(lines[0], "Waiting for sensor");
        }
        if (!s->sensor_ok) {
            snprintf(text, sizeof(text), "SENSOR: %s", s->sensor_error ? s->sensor_error : "error");
            put(lines[1], text);
        }
    } else {
        if (!s->sensor_ok) {
            put(lines[0], "SENSOR FAULT");
        } else if (!s->map_verified) {
            put(lines[0], "REG MAP UNVERIFIED");
        } else if (s->have_readings) {
            const SensorReadings* r = &s->readings;
            if (r->has_n && r->has_p && r->has_k)
                snprintf(text, sizeof(text), "N:%u P:%u K:%u", (unsigned)r->nitrogen_mg_kg,
                         (unsigned)r->phosphorus_mg_kg, (unsigned)r->potassium_mg_kg);
            else
                snprintf(text, sizeof(text), "NPK:--");
            put(lines[0], text);
        } else {
            put(lines[0], "Waiting for sensor");
        }
        snprintf(text, sizeof(text), "CMD: %s", s->pump_event[0] != '\0' ? s->pump_event : "none yet");
        put(lines[1], text);
    }

    /* Fixed lines: the logical pump state with the link flags, then the operating mode. */
    snprintf(text, sizeof(text), "PUMP: %-3s W%c M%c T%c", s->pump_on ? "ON" : "OFF",
             s->wifi_ok ? '+' : '-', s->mqtt_ok ? '+' : '-', s->time_ok ? '+' : '-');
    put(lines[2], text);
    snprintf(text, sizeof(text), "MODE: %s", mode_label != NULL ? mode_label : "?");
    put(lines[3], text);
}

void display_format(const DisplayState* s, char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1]) {
    display_format_with_mode(s, pump_mode_name(), lines);
}

#ifdef ARDUINO
#include <U8g2lib.h>
#include <Wire.h>

/* Full-buffer, hardware I2C, SSD1306 128x32 (UNIVISION variant). */
static U8G2_SSD1306_128X32_UNIVISION_F_HW_I2C g_u8g2(U8G2_R0, U8X8_PIN_NONE);
static bool g_display_ok = false;

void display_begin(void) {
    g_u8g2.setI2CAddress(OLED_I2C_ADDRESS << 1);   /* U8g2 expects the 8-bit address (0x3C -> 0x78) */
    g_display_ok = g_u8g2.begin();
    if (!g_display_ok) return;
    g_u8g2.setFont(u8g2_font_5x8_tf);              /* 5x8 pixels: 4 lines of up to 25 characters */
    g_u8g2.clearBuffer();
    g_u8g2.drawStr(DISPLAY_X_OFFSET, 7, "AeroSoil starting");
    g_u8g2.sendBuffer();
}

void display_update(const DisplayState* state) {
    if (!g_display_ok) return;
    char lines[DISPLAY_LINES][DISPLAY_COLUMNS + 1];
    display_format(state, lines);
    g_u8g2.clearBuffer();
    for (int i = 0; i < DISPLAY_LINES; ++i) {
        g_u8g2.drawStr(DISPLAY_X_OFFSET, 7 + i * 8, lines[i]);    /* y is the text baseline */
    }
    g_u8g2.sendBuffer();
}
#endif
