"""Response Block (PENDING / CONFIRMED / REJECTED / TIMEOUT / FAILED), ACK idempotency, redelivery, latency fields.

Everything runs against the isolated in-memory broker / recording actuator: no real broker, no device, no pump.
"""

import json
import sqlite3

import pytest

from database import app_database
from database.app_database import get_app_connection
from helpers import DEVICE, FakeClock, RecordingActuator, feed, seed_profile
from services import command_view, event_log, settings_service
from services import event_types as ET
from services.mqtt_actuator import MqttActuator
from services.mqtt_bus import InMemoryBroker
from services.pump_controller import ControllerConfig, PumpController


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def actuator():
    return RecordingActuator()


@pytest.fixture
def ctl(clock, actuator):
    return PumpController(actuator, clock=clock,
                          config=ControllerConfig(ack_timeout_s=10, mismatch_grace_s=15,
                                                  redeliver_after_s=3, max_redeliveries=2))


@pytest.fixture
def ready(clock):
    seed_profile()
    settings_service.persist_mode("MANUAL", actor="test")
    feed(clock, moisture=30.0)


def ack(ctl, command_id, reported, result="accepted", reason=None, **extra):
    ctl.handle_ack({"command_id": command_id, "device_id": DEVICE, "result": result,
                    "reported_state": reported, "reason": reason, **extra})


def block(ctl, command_id):
    return ctl.get_command(command_id)["response_block"]


def events(kind):
    conn = get_app_connection()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM system_events WHERE event_type = ?", (kind,))]
    finally:
        conn.close()


# ------------------------------------------------------------------ PENDING
def test_published_command_is_pending_not_confirmed(ctl, ready):
    result = ctl.request(True, "USER", device_id=DEVICE)
    assert result.accepted and result.status == "published"        # what HTTP 202 reports
    b = block(ctl, result.command_id)
    assert b["command_status"] == "PENDING" and b["lifecycle_status"] == "published"
    assert b["desired_state"] is True
    assert b["device_acknowledged"] is False and b["confirmed_at"] is None
    assert b["reported_state"] is None                              # nobody has reported yet: not copied from desired
    assert b["created_at"] and b["published_at"]
    assert "Waiting for ESP32 confirmation" in b["message"]
    assert b["operating_mode"] is None and b["operating_mode_source"] == "unknown"


def test_broker_puback_alone_never_confirms(ctl, ready, actuator):
    actuator.unconfirmed = False                                    # broker says PUBACK received
    result = ctl.request(True, "USER", device_id=DEVICE)
    assert result.detail["broker_confirmed"] is True
    assert block(ctl, result.command_id)["command_status"] == "PENDING"


def test_pending_shows_the_devices_latest_reported_state_not_the_desired_one(ctl, ready, clock):
    ctl.handle_telemetry(feed(clock, moisture=30.0, pump=False))
    result = ctl.request(True, "USER", device_id=DEVICE)
    b = block(ctl, result.command_id)
    assert b["command_status"] == "PENDING" and b["desired_state"] is True
    assert b["reported_state"] is False and b["reported_state_source"] == "telemetry"


# ------------------------------------------------------------------ CONFIRMED
def test_confirmed_only_after_a_device_ack_reporting_the_desired_state(ctl, ready, clock):
    result = ctl.request(True, "USER", device_id=DEVICE)
    clock.advance(0.25)
    ack(ctl, result.command_id, True, operating_mode="SIMULATION", processing_ms=4)
    b = block(ctl, result.command_id)
    assert b["command_status"] == "CONFIRMED" and b["lifecycle_status"] == "confirmed"
    assert b["desired_state"] is True and b["reported_state"] is True and b["reported_state_source"] == "ack"
    assert b["device_acknowledged"] is True and b["device_ack_result"] == "accepted"
    assert b["operating_mode"] == "SIMULATION" and b["operating_mode_source"] == "ack"
    assert b["message"] == "ESP32 confirmed the simulated Pump state update."
    assert b["confirmed_at"] and b["acknowledged_at"]
    assert b["latency_ms"]["ack_round_trip"] == 250.0              # backend clock only
    assert b["latency_ms"]["device_processing"] == 4               # device clock only
    assert b["latency_ms"]["created_to_confirmed"] == 250.0


def test_ack_reporting_the_opposite_state_is_not_confirmation(ctl, ready):
    """Gap in the older suite: an accepted ack whose reported_state differs from the desired state."""
    result = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, result.command_id, False)
    b = block(ctl, result.command_id)
    assert b["command_status"] == "PENDING" and b["lifecycle_status"] == "acknowledged"
    assert b["desired_state"] is True and b["reported_state"] is False and b["device_acknowledged"] is True
    assert ctl.status(DEVICE)["confirmation"] == "mismatch"
    assert events(ET.PUMP_STATE_MISMATCH)


def test_ack_without_reported_state_is_pending_until_telemetry_confirms(ctl, ready, clock):
    result = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, result.command_id, None)
    assert block(ctl, result.command_id)["command_status"] == "PENDING"
    clock.advance(5)
    ctl.handle_telemetry(feed(clock, moisture=31.0, pump=True))
    b = block(ctl, result.command_id)
    assert b["command_status"] == "CONFIRMED"


def test_physical_mode_message_does_not_claim_position_feedback(ctl, ready):
    result = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, result.command_id, True, operating_mode="PHYSICAL")
    assert "no position feedback" in block(ctl, result.command_id)["message"]


# ------------------------------------------------------------------ REJECTED
def test_device_rejection_shows_the_actual_reason(ctl, ready):
    result = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, result.command_id, False, result="rejected", reason="expired", operating_mode="SIMULATION")
    b = block(ctl, result.command_id)
    assert b["command_status"] == "REJECTED" and b["rejected_by"] == "device"
    assert b["reason"] == "expired" and b["device_acknowledged"] is True
    assert b["desired_state"] is True and b["reported_state"] is False
    assert b["message"] == "ESP32 rejected the command: expired."


def test_backend_rejection_is_marked_as_backend(ctl, clock):
    settings_service.persist_mode("MANUAL")
    feed(clock)
    result = ctl.request(True, "USER", device_id=DEVICE)             # no plant profile -> rejected by the controller
    b = block(ctl, result.command_id)
    assert b["command_status"] == "REJECTED" and b["rejected_by"] == "backend"
    assert b["reason"] == "no_active_profile" and b["device_acknowledged"] is False


# ------------------------------------------------------------------ TIMEOUT
def test_timeout_when_no_ack_then_a_late_ack_corrects_it(ctl, ready, clock):
    result = ctl.request(True, "USER", device_id=DEVICE)
    clock.advance(11)
    ctl.tick()
    b = block(ctl, result.command_id)
    assert b["command_status"] == "TIMEOUT" and b["reason"] == "ack_timeout"
    assert b["device_acknowledged"] is False and "unknown" in b["message"]
    ack(ctl, result.command_id, True)                                # the device did answer, late
    assert block(ctl, result.command_id)["command_status"] == "CONFIRMED"


# ------------------------------------------------------------------ FAILED
def test_publish_failure_is_failed(ctl, ready, actuator):
    actuator.fail = True
    result = ctl.request(True, "USER", device_id=DEVICE)
    b = block(ctl, result.command_id)
    assert not result.accepted and b["command_status"] == "FAILED"
    assert "publish_failed" in b["reason"] and b["published_at"] is None


def test_superseded_command_is_failed(ctl, ready, clock):
    first = ctl.request(True, "USER", device_id=DEVICE)
    ctl.request(False, "USER", device_id=DEVICE)
    b = block(ctl, first.command_id)
    assert b["command_status"] == "FAILED" and b["reason"].startswith("superseded_by:")


# ------------------------------------------------------------------ mapping
@pytest.mark.parametrize("lifecycle,expected", [
    ("requested", "PENDING"), ("accepted", "PENDING"), ("published", "PENDING"), ("acknowledged", "PENDING"),
    ("confirmed", "CONFIRMED"), ("rejected", "REJECTED"), ("timed_out", "TIMEOUT"), ("failed", "FAILED"),
    ("something_new", "PENDING"),
])
def test_every_lifecycle_status_maps_and_unknown_is_never_confirmed(lifecycle, expected):
    assert command_view.command_status(lifecycle) == expected


def test_last_known_mode_is_shown_for_a_new_pending_command(ctl, ready, clock):
    first = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, first.command_id, True, operating_mode="SIMULATION")
    clock.advance(1)
    second = ctl.request(False, "USER", device_id=DEVICE)
    b = block(ctl, second.command_id)
    assert b["command_status"] == "PENDING"
    assert b["operating_mode"] == "SIMULATION" and b["operating_mode_source"] == "last_known"


def test_response_block_is_in_command_list_and_status(ctl, ready):
    result = ctl.request(True, "USER", device_id=DEVICE)
    listed = ctl.list_commands(device_id=DEVICE)
    assert listed[0]["response_block"]["command_id"] == result.command_id
    assert ctl.status(DEVICE)["last_command"]["response_block"]["command_status"] == "PENDING"


# ------------------------------------------------------------------ ACK idempotency / validation
def test_repeated_ack_is_idempotent_and_does_not_rewrite_state(ctl, ready, clock):
    result = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, result.command_id, True)
    before = ctl.get_command(result.command_id)
    clock.advance(30)
    ctl.handle_telemetry(feed(clock, moisture=40.0, pump=False))     # the pump has since been switched off
    ack(ctl, result.command_id, True)                                # replayed (cached) ack with the OLD state
    after = ctl.get_command(result.command_id)
    assert after["status"] == "confirmed" and after["confirmed_ts"] == before["confirmed_ts"]
    assert after["ack_count"] == 2 and after["acknowledged_ts"] == before["acknowledged_ts"]
    assert ctl.status(DEVICE)["reported_state"] is False             # stale ack did not overwrite the newer report
    assert events(ET.PUMP_ACK_DUPLICATE)


def test_rejection_cannot_rewrite_a_confirmed_command(ctl, ready):
    result = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, result.command_id, True)
    ack(ctl, result.command_id, False, result="rejected", reason="expired")
    assert block(ctl, result.command_id)["command_status"] == "CONFIRMED"
    assert any(e["status"] == "contradictory" for e in events(ET.PUMP_ACK_DUPLICATE))


def test_ack_from_another_device_is_ignored(ctl, ready):
    result = ctl.request(True, "USER", device_id=DEVICE)
    ctl.handle_ack({"command_id": result.command_id, "device_id": "other_station", "result": "accepted",
                    "reported_state": True})
    assert block(ctl, result.command_id)["command_status"] == "PENDING"


def test_ack_with_unknown_mode_value_is_not_stored(ctl, ready):
    result = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, result.command_id, True, operating_mode="TURBO", processing_ms="fast")
    b = block(ctl, result.command_id)
    assert b["operating_mode"] is None and b["latency_ms"]["device_processing"] is None


# ------------------------------------------------------------------ redelivery
def test_unanswered_command_is_redelivered_with_the_same_id_and_expiry(ctl, ready, actuator, clock):
    result = ctl.request(True, "USER", device_id=DEVICE)
    assert len(actuator.sent) == 1
    clock.advance(2)
    assert ctl.tick()["redelivered"] == 0                            # not yet
    clock.advance(1.5)
    assert ctl.tick()["redelivered"] == 1
    first, again = actuator.sent
    assert again == first                                            # same id, same issued_at / expires_at (TTL not extended)
    assert ctl.get_command(result.command_id)["publish_attempts"] == 2
    assert events(ET.PUMP_COMMAND_REDELIVERED)


def test_redelivery_is_bounded_and_stops_when_an_ack_arrives_or_the_command_expires(ctl, ready, actuator, clock):
    r1 = ctl.request(True, "USER", device_id=DEVICE)
    for _ in range(6):
        clock.advance(3.1)
        ctl.tick(clock())
    own = [c for c in actuator.sent if c["command_id"] == r1.command_id]
    assert len(own) == 3                                             # 1 original + max_redeliveries (2), then it stops
    assert all(c == own[0] for c in own)
    ack(ctl, r1.command_id, True)

    clock.advance(40)
    feed(clock, moisture=30.0)
    ctl.request(False, "USER", device_id=DEVICE)
    ack(ctl, ctl.list_commands(device_id=DEVICE)[0]["command_id"], False)
    sent = len(actuator.sent)
    clock.advance(500)
    feed(clock, moisture=30.0)
    ctl.tick()
    assert len(actuator.sent) == sent                                # nothing pending, nothing re-sent


def test_redelivery_can_be_disabled(clock, actuator, ready):
    ctl = PumpController(actuator, clock=clock, config=ControllerConfig(redeliver_after_s=0))
    ctl.request(True, "USER", device_id=DEVICE)
    clock.advance(9)
    assert ctl.tick()["redelivered"] == 0 and len(actuator.sent) == 1


def test_lost_ack_is_recovered_end_to_end_over_the_in_memory_broker(clock):
    """Device applies the command but its QoS 0 ack is lost; the redelivery makes it answer with the cached ack."""
    seed_profile(); settings_service.persist_mode("MANUAL"); feed(clock, moisture=30.0)
    broker = InMemoryBroker()
    try:
        backend, device = broker.client("backend"), broker.client("esp32")
        backend.connect(); device.connect()
        actuator = MqttActuator(backend, "t/pump", "t/pump/ack")
        ctl = PumpController(actuator, clock=clock, config=ControllerConfig(redeliver_after_s=3))
        actuator.listen_for_acks(ctl.handle_ack)

        state = {"on": False, "seen": {}, "drop_next_ack": True, "received": 0}

        def on_command(topic, raw):
            cmd = json.loads(raw)
            state["received"] += 1
            if cmd["command_id"] not in state["seen"]:                # act once
                state["on"] = cmd["pump_state"]
                state["seen"][cmd["command_id"]] = {
                    "command_id": cmd["command_id"], "device_id": DEVICE, "result": "accepted", "reason": None,
                    "reported_state": state["on"], "timestamp": int(clock()), "operating_mode": "SIMULATION",
                    "processing_ms": 2}
            if state["drop_next_ack"]:                                # the QoS 0 ack never arrives
                state["drop_next_ack"] = False
                return
            device.publish("t/pump/ack", json.dumps(state["seen"][cmd["command_id"]]), qos=0)

        device.subscribe("t/pump", on_command)

        result = ctl.request(True, "USER", device_id=DEVICE)
        broker.wait_idle()
        assert state["on"] is True and block(ctl, result.command_id)["command_status"] == "PENDING"

        clock.advance(3.5)
        assert ctl.tick()["redelivered"] == 1
        broker.wait_idle()
        b = block(ctl, result.command_id)
        assert state["received"] == 2 and b["command_status"] == "CONFIRMED"
        assert b["operating_mode"] == "SIMULATION" and b["publish_attempts"] == 2
        assert broker.callback_errors == []
    finally:
        broker.close()


# ------------------------------------------------------------------ actuator payload + migration
def test_command_payload_carries_sent_at_ms_and_keeps_existing_keys():
    broker = InMemoryBroker()
    try:
        client = broker.client("backend"); client.connect()
        actuator = MqttActuator(client, "t/pump", "t/pump/ack")
        actuator.send({"command_id": "c1", "device_id": DEVICE, "pump_state": True, "issued_at": 1, "expires_at": 31, "source": "USER"})
        broker.wait_idle()
        payload = json.loads(broker.messages_on("t/pump")[0])
        assert payload["schema"] == 1 and payload["sent_at_ms"] > 1_600_000_000_000
        for key in ("command_id", "device_id", "pump_state", "issued_at", "expires_at", "source"):
            assert key in payload
    finally:
        broker.close()


def test_old_database_gets_the_new_columns(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE pump_commands (command_id TEXT PRIMARY KEY, device_id TEXT NOT NULL, desired_state INTEGER NOT NULL,
            source TEXT NOT NULL, status TEXT NOT NULL, created_ts REAL NOT NULL, expires_ts REAL NOT NULL, updated_ts REAL NOT NULL);
        CREATE TABLE pump_runtime (device_id TEXT PRIMARY KEY, updated_ts REAL NOT NULL);
        INSERT INTO pump_commands VALUES ('old1','d',1,'USER','confirmed',1,2,3);
    """)
    conn.commit(); conn.close()
    app_database.init_app_database(path)
    conn = sqlite3.connect(path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pump_commands)")}
    rt_cols = {r[1] for r in conn.execute("PRAGMA table_info(pump_runtime)")}
    row = conn.execute("SELECT publish_attempts, ack_count, device_operating_mode FROM pump_commands").fetchone()
    conn.close()
    assert {"publish_duration_ms", "publish_attempts", "last_publish_ts", "ack_count",
            "device_operating_mode", "device_processing_ms"} <= cols
    assert "device_operating_mode" in rt_cols
    assert row == (1, 0, None)                                       # existing rows keep working
