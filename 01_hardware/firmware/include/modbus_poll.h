#pragma once
/*
 * Non-blocking Modbus RTU "read holding registers" master.
 *
 * The old sensor_read() waited for the answer inside loop() (a delay(1) loop with a 500 ms timeout, plus a blocking
 * Serial2.flush()), so MQTT, the pump failsafe and the display were frozen while the sensor was being read - or
 * while it was NOT answering. This state machine does the same job in short steps: modbus_poll_step() only looks at
 * the bytes that are already there and returns immediately, so loop() keeps servicing MQTT between the steps.
 *
 *   IDLE --start--> TX_WAIT --(frame has left the UART)--> RX_WAIT --(complete / silent / timeout)--> DONE
 *
 * The UART and the RS485 driver-enable pin are reached through function pointers, so the logic is host-testable.
 */

#include <stddef.h>
#include <stdint.h>

#include "modbus_rtu.h"

#define MODBUS_POLL_MAX_REGISTERS 16
#define MODBUS_POLL_RX_MAX        48

typedef struct {
    void*  ctx;
    void   (*drain_rx)(void* ctx);                          /* drop stale bytes */
    void   (*set_transmit)(void* ctx, bool transmit);       /* RS485 DE/RE: true = driver on */
    size_t (*write)(void* ctx, const uint8_t* data, size_t length);
    int    (*read_byte)(void* ctx);                         /* next received byte, or -1 when none */
} ModbusTransport;

typedef enum { MBP_IDLE = 0, MBP_TX_WAIT, MBP_RX_WAIT, MBP_DONE } ModbusPollState;

typedef enum {
    MBP_PENDING = 0,      /* not finished: call again */
    MBP_OK,               /* registers available */
    MBP_NO_RESPONSE,      /* nothing (or not even a minimal frame) received in time */
    MBP_PROTOCOL_ERROR    /* a frame arrived but is invalid: see modbus_poll_status() */
} ModbusPollResult;

typedef struct {
    ModbusTransport io;
    ModbusPollState state;
    uint8_t   slave, function;
    uint16_t  count;
    uint32_t  tx_ms;            /* how long the request needs on the wire */
    uint32_t  timeout_ms;
    uint32_t  started_ms;       /* start() */
    uint32_t  rx_started_ms;    /* driver released, listening */
    uint32_t  last_byte_ms;
    uint8_t   rx[MODBUS_POLL_RX_MAX];
    size_t    rx_len;
    uint16_t  registers[MODBUS_POLL_MAX_REGISTERS];
    ModbusStatus     status;
    ModbusPollResult result;
} ModbusPoller;

/* Must be called once on a new (non-static) poller; static storage is already zeroed and equivalent. */
void modbus_poll_init(ModbusPoller* p);

/* Sends the request and returns at once. False when the arguments are invalid or a poll is already running. */
bool modbus_poll_start(ModbusPoller* p, const ModbusTransport* io, uint8_t slave, uint8_t function, uint16_t start,
                       uint16_t count, uint32_t baud, uint32_t now_ms, uint32_t timeout_ms);

/* Advances the machine. Never waits. Returns MBP_PENDING until a final result exists (then it keeps returning it). */
ModbusPollResult modbus_poll_step(ModbusPoller* p, uint32_t now_ms);

bool            modbus_poll_busy(const ModbusPoller* p);
const uint16_t* modbus_poll_registers(const ModbusPoller* p);
ModbusStatus    modbus_poll_status(const ModbusPoller* p);   /* parse status of the last frame */
void            modbus_poll_reset(ModbusPoller* p);          /* back to IDLE (aborts a running poll) */
