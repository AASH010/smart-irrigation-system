#include "time_manager.h"

#include "config.h"

bool time_is_valid(int64_t unix_seconds) {
    return unix_seconds >= MIN_VALID_UNIX_TIME;
}

#ifdef ARDUINO
#include <Arduino.h>
#include <sys/time.h>
#include <time.h>

void time_manager_begin(void) {
    configTime(0, 0, NTP_SERVER_1, NTP_SERVER_2);   /* UTC: the schema's timestamp is Unix time */
}

int64_t time_manager_unix(void) {
    const time_t now = time(NULL);
    return time_is_valid((int64_t)now) ? (int64_t)now : 0;
}

int64_t time_manager_unix_ms(void) {
    struct timeval tv;
    if (gettimeofday(&tv, NULL) != 0 || !time_is_valid((int64_t)tv.tv_sec)) return 0;
    return (int64_t)tv.tv_sec * 1000 + (int64_t)(tv.tv_usec / 1000);
}
#endif
