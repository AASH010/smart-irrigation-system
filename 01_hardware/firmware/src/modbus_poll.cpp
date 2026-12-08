#include "modbus_poll.h"

#include <string.h>

#include "config.h"

static bool elapsed(uint32_t now_ms, uint32_t since_ms, uint32_t span_ms) {
    return (uint32_t)(now_ms - since_ms) >= span_ms;
}

void modbus_poll_init(ModbusPoller* p) { if (p != NULL) memset(p, 0, sizeof(*p)); }

void modbus_poll_reset(ModbusPoller* p) {
    if (p == NULL) return;
    if (p->state == MBP_TX_WAIT && p->io.set_transmit != NULL) p->io.set_transmit(p->io.ctx, false);
    p->state = MBP_IDLE;
    p->result = MBP_PENDING;
}

bool modbus_poll_busy(const ModbusPoller* p) { return p != NULL && (p->state == MBP_TX_WAIT || p->state == MBP_RX_WAIT); }

const uint16_t* modbus_poll_registers(const ModbusPoller* p) { return p->registers; }
ModbusStatus    modbus_poll_status(const ModbusPoller* p) { return p->status; }

bool modbus_poll_start(ModbusPoller* p, const ModbusTransport* io, uint8_t slave, uint8_t function, uint16_t start,
                       uint16_t count, uint32_t baud, uint32_t now_ms, uint32_t timeout_ms) {
    if (p == NULL || io == NULL || io->write == NULL || io->read_byte == NULL || io->set_transmit == NULL) return false;
    if (count == 0 || count > MODBUS_POLL_MAX_REGISTERS || baud == 0) return false;
    if (modbus_poll_busy(p)) return false;
    if (modbus_expected_response_length(count) > MODBUS_POLL_RX_MAX) return false;

    uint8_t request[8];
    size_t n = modbus_build_read_request(slave, function, start, count, request, sizeof(request));
    if (n == 0) return false;

    memset(p, 0, sizeof(*p));
    p->io = *io;
    p->slave = slave;
    p->function = function;
    p->count = count;
    p->timeout_ms = timeout_ms;
    p->started_ms = now_ms;
    /* 11 bit times per byte (start + 8 data + parity/second stop) rounded up, plus a guard for the UART FIFO. */
    p->tx_ms = (uint32_t)((n * 11UL * 1000UL + baud - 1) / baud) + MODBUS_TX_GUARD_MS;

    if (p->io.drain_rx != NULL) p->io.drain_rx(p->io.ctx);
    p->io.set_transmit(p->io.ctx, true);
    p->io.write(p->io.ctx, request, n);          /* goes into the UART buffer: does not wait for the wire */
    p->state = MBP_TX_WAIT;
    p->result = MBP_PENDING;
    return true;
}

static ModbusPollResult finish(ModbusPoller* p) {
    p->state = MBP_DONE;
    if (p->rx_len == 0) { p->status = MODBUS_TOO_SHORT; p->result = MBP_NO_RESPONSE; return p->result; }
    p->status = modbus_parse_read_response(p->rx, p->rx_len, p->slave, p->function, p->count, p->registers);
    if (p->status == MODBUS_OK)               p->result = MBP_OK;
    else if (p->status == MODBUS_TOO_SHORT)   p->result = MBP_NO_RESPONSE;
    else                                      p->result = MBP_PROTOCOL_ERROR;
    return p->result;
}

ModbusPollResult modbus_poll_step(ModbusPoller* p, uint32_t now_ms) {
    if (p == NULL) return MBP_NO_RESPONSE;
    if (p->state == MBP_DONE) return p->result;
    if (p->state == MBP_IDLE) return MBP_PENDING;

    if (p->state == MBP_TX_WAIT) {
        if (!elapsed(now_ms, p->started_ms, p->tx_ms)) return MBP_PENDING;
        p->io.set_transmit(p->io.ctx, false);    /* last byte is out: listen */
        p->state = MBP_RX_WAIT;
        p->rx_started_ms = p->last_byte_ms = now_ms;
    }

    /* RX_WAIT: take what is there, never wait for more. */
    for (int guard = 0; guard < MODBUS_POLL_RX_MAX; ++guard) {
        int b = p->io.read_byte(p->io.ctx);
        if (b < 0) break;
        if (p->rx_len < MODBUS_POLL_RX_MAX) p->rx[p->rx_len++] = (uint8_t)b;
        p->last_byte_ms = now_ms;
    }

    const size_t expected = modbus_expected_response_length(p->count);
    if (p->rx_len >= expected) return finish(p);
    if (p->rx_len >= 5 && p->rx[1] == (uint8_t)(p->function | 0x80)) return finish(p);      /* exception frame is complete */
    if (p->rx_len > 0 && elapsed(now_ms, p->last_byte_ms, MODBUS_FRAME_GAP_MS)) return finish(p);   /* silence: short frame */
    if (elapsed(now_ms, p->rx_started_ms, p->timeout_ms)) return finish(p);
    return MBP_PENDING;
}
