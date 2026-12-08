#pragma once
/* Time via NTP. The backend needs a REAL Unix timestamp: nothing is published before the first sync. */

#include <stdint.h>

/* Pure: is this a believable current time (not the ~1970 value of an unsynchronised clock)? */
bool time_is_valid(int64_t unix_seconds);

/* ESP32 only */
void    time_manager_begin(void);   /* starts SNTP (UTC) */
int64_t time_manager_unix(void);    /* current Unix time, or 0 if not synchronised yet */
int64_t time_manager_unix_ms(void); /* same in milliseconds (SNTP clock, accuracy = NTP + drift since the last sync), 0 if not synchronised */
