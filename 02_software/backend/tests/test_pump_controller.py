"""PumpController: admission rules, lifecycle, honesty about confirmation, safety."""

import threading

import pytest

from database.app_database import get_app_connection
from helpers import DEVICE, FakeClock, RecordingActuator, feed, seed_profile
from services import event_log, settings_service
from services import event_types as ET
from services.pump_controller import ControllerConfig, PumpController


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def actuator():
    return RecordingActuator()


@pytest.fixture
def ctl(clock, actuator):
    return PumpController(actuator, clock=clock, config=ControllerConfig(ack_timeout_s=10, mismatch_grace_s=15))


@pytest.fixture
def ready(clock):
    """Profile saved, fresh dry telemetry, MANUAL mode."""
    seed_profile()
    settings_service.persist_mode("MANUAL", actor="test")
    feed(clock, moisture=30.0)


def ack(ctl, command_id, reported, result="accepted", reason=None):
    ctl.handle_ack({"command_id": command_id, "device_id": DEVICE, "result": result,
                    "reported_state": reported, "reason": reason})


# ------------------------------------------------------------------ admission
def test_on_rejected_without_profile(ctl, clock):
    settings_service.persist_mode("MANUAL")
    feed(clock)
    result = ctl.request(True, "USER", device_id=DEVICE)
    assert not result.accepted and result.reason == "no_active_profile"


def test_on_rejected_when_telemetry_missing_stale_or_invalid(ctl, clock):
    seed_profile()
    settings_service.persist_mode("MANUAL")
    assert ctl.request(True, "USER", device_id=DEVICE).reason == "telemetry_missing"
    feed(clock)
    clock.advance(61)  # freshness limit is 60 s
    assert ctl.request(True, "USER", device_id=DEVICE).reason == "telemetry_stale"
    feed(clock, moisture=30.0)
    from database.app_database import get_app_connection as g
    conn = g(); conn.execute("UPDATE device_state SET moisture = NULL"); conn.close()
    assert ctl.request(True, "USER", device_id=DEVICE).reason == "telemetry_invalid"


def test_user_on_accepted_in_manual_and_payload_is_correct(ctl, ready, actuator, clock):
    result = ctl.request(True, "USER", device_id=DEVICE, requested_by="api", reason="water please")
    assert result.accepted and result.status == "published"
    payload = actuator.sent[0]
    assert payload["pump_state"] is True and payload["device_id"] == DEVICE
    assert payload["command_id"] == result.command_id and payload["source"] == "USER"
    assert payload["expires_at"] - payload["issued_at"] == 30

    status = ctl.status(DEVICE)
    assert status["commanded_state"] is True
    assert status["confirmation"] == "unconfirmed" and status["is_confirmed"] is False
    assert status["reported_state"] in (None, False)  # nothing has reported ON yet


def test_mode_and_source_rules(ctl, ready, clock):
    settings_service.persist_mode("AUTO")
    assert ctl.request(True, "USER", device_id=DEVICE).reason == "user_on_not_allowed_in_auto_mode"
    assert ctl.request(True, "MANUAL_ASSIST", device_id=DEVICE).reason == "manual_assist_not_enabled"
    assert ctl.request(True, "SAFETY", device_id=DEVICE).reason == "safety_cannot_start_pump"
    settings_service.persist_mode("MANUAL")
    assert ctl.request(True, "AUTO", device_id=DEVICE).reason == "mode_not_auto"
    assert ctl.request(True, "MANUAL_ASSIST", device_id=DEVICE).reason == "manual_assist_not_enabled"
    settings_service.set_manual_assist(True)
    assert ctl.request(True, "MANUAL_ASSIST", device_id=DEVICE).accepted
    assert ctl.request(True, "BOGUS", device_id=DEVICE).reason == "invalid_source"


def test_user_off_allowed_in_auto_mode(ctl, ready, clock):
    first = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, first.command_id, True)
    settings_service.persist_mode("AUTO")
    assert ctl.request(False, "USER", device_id=DEVICE).accepted


# ------------------------------------------------------------------ confirmation honesty
def test_publish_alone_is_not_confirmation_ack_with_report_is(ctl, ready):
    result = ctl.request(True, "USER", device_id=DEVICE)
    assert ctl.get_command(result.command_id)["status"] == "published"
    ack(ctl, result.command_id, reported=True)
    assert ctl.get_command(result.command_id)["status"] == "confirmed"
    status = ctl.status(DEVICE)
    assert status["is_confirmed"] and status["reported_state"] is True


def test_ack_without_reported_state_is_acknowledged_not_confirmed(ctl, ready):
    result = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, result.command_id, reported=None)
    assert ctl.get_command(result.command_id)["status"] == "acknowledged"
    assert ctl.status(DEVICE)["is_confirmed"] is False


def test_later_telemetry_confirms_command(ctl, ready, clock):
    result = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, result.command_id, reported=None)
    clock.advance(5)
    ctl.handle_telemetry(feed(clock, moisture=31.0, pump=True))
    assert ctl.get_command(result.command_id)["status"] == "confirmed"


def test_telemetry_older_than_command_does_not_confirm(ctl, ready, clock):
    from helpers import snapshot
    result = ctl.request(True, "USER", device_id=DEVICE)
    ctl.handle_telemetry(snapshot(clock, pump=True, ts=clock.now - 5))
    assert ctl.get_command(result.command_id)["status"] == "published"


def test_ack_only_rule_ignores_telemetry(clock, actuator, ready):
    ctl = PumpController(actuator, clock=clock, config=ControllerConfig(confirmation_rule="ack"))
    result = ctl.request(True, "USER", device_id=DEVICE)
    clock.advance(5)
    ctl.handle_telemetry(feed(clock, pump=True))
    assert ctl.get_command(result.command_id)["status"] == "published"


def test_device_rejection_marks_command_rejected_and_ends_session(ctl, ready):
    result = ctl.request(True, "USER", device_id=DEVICE)
    ack(ctl, result.command_id, reported=False, result="rejected", reason="expired")
    command = ctl.get_command(result.command_id)
    assert command["status"] == "rejected" and command["failure_reason"] == "device_rejected:expired"
    status = ctl.status(DEVICE)
    assert status["commanded_state"] is False and status["running_for_s"] is None


def test_late_ack_after_timeout_is_recorded(ctl, ready, clock):
    result = ctl.request(True, "USER", device_id=DEVICE)
    clock.advance(11)
    ctl.tick()
    assert ctl.get_command(result.command_id)["status"] == "timed_out"
    ack(ctl, result.command_id, reported=True)
    assert ctl.get_command(result.command_id)["status"] == "confirmed"


def test_unknown_and_malformed_acks_are_logged_not_fatal(ctl, ready):
    ctl.handle_ack({"command_id": "nope", "result": "accepted"})
    ctl.handle_ack({"garbage": True})
    statuses = [e["status"] for e in event_log.query_events(event_type=ET.PUMP_COMMAND_ACKNOWLEDGED)["events"]]
    assert set(statuses) == {"unknown_command", "malformed"}


# ------------------------------------------------------------------ publish failures
def test_publish_failure_rolls_back_on_command(ctl, ready, actuator):
    actuator.fail = True
    result = ctl.request(True, "USER", device_id=DEVICE)
    assert not result.accepted and result.status == "failed" and result.reason == "publish_failed"
    status = ctl.status(DEVICE)
    assert status["commanded_state"] is False and status["running_for_s"] is None
    assert status["confirmation"] == "unknown"
    assert event_log.count_events(ET.PUMP_COMMAND_PUBLISH_FAILED) == 1


def test_unconfirmed_broker_publish_is_published_but_flagged(ctl, ready, actuator):
    actuator.unconfirmed = True
    result = ctl.request(True, "USER", device_id=DEVICE)
    assert result.accepted and result.detail["broker_confirmed"] is False
    assert ctl.status(DEVICE)["is_confirmed"] is False


def test_ack_timeout_marks_unknown_and_stops_unconfirmed_on(ctl, ready, clock, actuator):
    result = ctl.request(True, "USER", device_id=DEVICE)
    clock.advance(11)
    stats = ctl.tick()
    assert stats["timed_out"] == 1
    assert ctl.get_command(result.command_id)["status"] == "timed_out"
    # fail-safe: an ON that was never confirmed is followed by a SAFETY OFF
    assert actuator.sent[-1]["pump_state"] is False and actuator.sent[-1]["source"] == "SAFETY"
    assert event_log.count_events(ET.PUMP_COMMAND_TIMED_OUT) == 1
    assert event_log.count_events(ET.PUMP_STATE_UNKNOWN) >= 1


# ------------------------------------------------------------------ idempotency & concurrency
def test_idempotency_key_returns_same_command_and_publishes_once(ctl, ready, actuator):
    first = ctl.request(True, "USER", device_id=DEVICE, idempotency_key="k1")
    again = ctl.request(True, "USER", device_id=DEVICE, idempotency_key="k1")
    assert again.command_id == first.command_id and again.idempotent_replay
    assert len(actuator.sent) == 1


def test_concurrent_on_requests_only_one_wins(ctl, ready, actuator):
    results = []
    barrier = threading.Barrier(8)

    def worker():
        barrier.wait()
        results.append(ctl.request(True, "USER", device_id=DEVICE))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in threads]; [t.join() for t in threads]

    assert sum(1 for r in results if r.accepted) == 1
    assert len(actuator.sent) == 1
    assert {r.reason for r in results if not r.accepted} <= {"already_in_requested_state", "command_in_flight"}


def test_second_on_while_first_in_flight_is_rejected(ctl, ready):
    ctl.request(True, "USER", device_id=DEVICE)
    assert ctl.request(True, "USER", device_id=DEVICE).reason in ("already_in_requested_state", "command_in_flight")


# ------------------------------------------------------------------ cooldown / caps / OFF rules
def run_cycle(ctl, clock, run_s=20):
    on = ctl.request(True, "USER", device_id=DEVICE)
    assert on.accepted, on.reason
    ack(ctl, on.command_id, True)
    clock.advance(run_s)
    feed(clock, pump=True)
    off = ctl.request(False, "USER", device_id=DEVICE)
    ack(ctl, off.command_id, False)
    return off


def test_cooldown_blocks_restart_until_min_off_passes(ctl, ready, clock):
    run_cycle(ctl, clock)
    feed(clock)
    blocked = ctl.request(True, "USER", device_id=DEVICE)
    assert blocked.reason == "cooldown_active" and blocked.detail["remaining_s"] > 0
    clock.advance(31)
    feed(clock)
    assert ctl.request(True, "USER", device_id=DEVICE).accepted


def test_daily_cap_blocks_further_watering(ctl, ready, clock):
    seed_profile(daily_cap_s=150, max_runtime_s=120, min_off_s=1)
    run_cycle(ctl, clock, run_s=100)
    clock.advance(2); feed(clock)
    assert ctl.request(True, "USER", device_id=DEVICE).accepted  # 100 s used, cap 150
    # second run would exceed the cap
    cmd = ctl.status(DEVICE)["last_command"]
    ack(ctl, cmd["command_id"], True)
    clock.advance(60); feed(clock, pump=True)
    off = ctl.request(False, "USER", device_id=DEVICE); ack(ctl, off.command_id, False)
    clock.advance(2); feed(clock)
    assert ctl.request(True, "USER", device_id=DEVICE).reason == "daily_cap_reached"


def test_off_is_always_allowed_even_with_stale_telemetry_and_no_profile(ctl, ready, clock):
    on = ctl.request(True, "USER", device_id=DEVICE); ack(ctl, on.command_id, True)
    clock.advance(500)  # telemetry long stale
    off = ctl.request(False, "USER", device_id=DEVICE)
    assert off.accepted


def test_off_when_already_confirmed_off_is_a_noop_rejection(ctl, ready, clock):
    run_cycle(ctl, clock)
    assert ctl.request(False, "USER", device_id=DEVICE).reason == "already_in_requested_state"


# ------------------------------------------------------------------ mandatory safety
def test_max_runtime_triggers_safety_stop_and_blocks_restart(ctl, ready, clock, actuator):
    on = ctl.request(True, "USER", device_id=DEVICE); ack(ctl, on.command_id, True)
    clock.advance(119); feed(clock, pump=True)
    assert ctl.tick()["safety_stops"] == 0
    clock.advance(2); feed(clock, pump=True)
    assert ctl.tick()["safety_stops"] == 1

    stop = actuator.sent[-1]
    assert stop["pump_state"] is False and stop["source"] == "SAFETY"
    status = ctl.status(DEVICE)
    assert status["safety_override_active"] and status["safety_override_reason"] == "max_runtime_reached"
    critical = event_log.query_events(event_type=ET.PUMP_SAFETY_STOP)["events"]
    assert len(critical) == 1 and critical[0]["severity"] == "critical"

    # restart is blocked while the override stands...
    assert ctl.request(True, "USER", device_id=DEVICE).reason == "safety_override_active"
    # ...and cleared only once OFF is confirmed
    ack(ctl, stop["command_id"], False)
    assert ctl.status(DEVICE)["safety_override_active"] is False
    assert event_log.count_events(ET.PUMP_SAFETY_CLEARED) == 1
    assert ctl.request(True, "USER", device_id=DEVICE).reason == "cooldown_active"


def test_safety_stop_works_in_every_mode_and_with_assist_disabled(ctl, ready, clock, actuator):
    settings_service.set_manual_assist(False)
    on = ctl.request(True, "USER", device_id=DEVICE); ack(ctl, on.command_id, True)
    settings_service.persist_mode("AUTO")  # mode switch must not reset runtime accounting
    clock.advance(130); feed(clock, pump=True)
    ctl.tick()
    assert actuator.sent[-1]["source"] == "SAFETY"


def test_stale_telemetry_while_on_stops_pump(ctl, ready, clock, actuator):
    on = ctl.request(True, "USER", device_id=DEVICE); ack(ctl, on.command_id, True)
    clock.advance(70)  # no new telemetry; limit is 60 s
    ctl.tick()
    assert actuator.sent[-1]["pump_state"] is False
    assert ctl.status(DEVICE)["safety_override_reason"] == "stale_telemetry_while_on"


def test_invalid_moisture_while_on_stops_pump(ctl, ready, clock, actuator):
    on = ctl.request(True, "USER", device_id=DEVICE); ack(ctl, on.command_id, True)
    clock.advance(5)
    conn = get_app_connection()
    conn.execute("UPDATE device_state SET moisture = NULL, last_timestamp = ?", (int(clock.now),)); conn.close()
    ctl.tick()
    assert ctl.status(DEVICE)["safety_override_reason"] == "invalid_moisture_while_on"


def test_reported_on_while_commanded_off_creates_mismatch_and_stops(ctl, ready, clock, actuator):
    run_cycle(ctl, clock)
    clock.advance(40)
    ctl.handle_telemetry(feed(clock, pump=True))  # device says ON although OFF was commanded
    assert event_log.count_events(ET.PUMP_STATE_MISMATCH) >= 1
    assert actuator.sent[-1]["pump_state"] is False and actuator.sent[-1]["source"] == "SAFETY"
    assert ctl.status(DEVICE)["confirmation"] in ("mismatch", "unconfirmed")


def test_reported_off_while_commanded_on_does_not_retry_on(ctl, ready, clock, actuator):
    on = ctl.request(True, "USER", device_id=DEVICE); ack(ctl, on.command_id, True)
    clock.advance(40)
    sent_before = len(actuator.sent)
    ctl.handle_telemetry(feed(clock, pump=False))
    assert len(actuator.sent) == sent_before  # never re-issues ON
    status = ctl.status(DEVICE)
    assert status["commanded_state"] is False and status["running_for_s"] is None


def test_first_telemetry_adopts_reported_state(ctl, clock):
    seed_profile()
    ctl.handle_telemetry(feed(clock, pump=True))
    status = ctl.status(DEVICE)
    assert status["commanded_state"] is True and status["reported_state"] is True
    assert status["running_for_s"] == 0


def test_failed_safety_off_is_retried_then_escalated_critical(ctl, ready, clock, actuator):
    on = ctl.request(True, "USER", device_id=DEVICE); ack(ctl, on.command_id, True)
    clock.advance(130); feed(clock, pump=True)
    actuator.fail = True
    ctl.tick()                                   # first safety stop: publish fails
    for _ in range(4):
        clock.advance(6); feed(clock, pump=True)
        ctl.tick()                               # throttled retries every >= 5 s
    assert event_log.count_events(ET.PUMP_COMMAND_PUBLISH_FAILED) >= 3
    critical = [e for e in event_log.query_events(event_type=ET.PUMP_STATE_UNKNOWN)["events"]
                if e["severity"] == "critical"]
    assert len(critical) == 1 and "manual intervention" in critical[0]["reason"]

    actuator.fail = False                        # broker recovers: the stop finally goes out
    clock.advance(6); feed(clock, pump=True)
    ctl.tick()
    assert actuator.sent[-1]["pump_state"] is False and actuator.sent[-1]["source"] == "SAFETY"
    ack(ctl, actuator.sent[-1]["command_id"], False)
    assert ctl.status(DEVICE)["safety_override_active"] is False


def test_safety_retries_are_throttled(ctl, ready, clock, actuator):
    on = ctl.request(True, "USER", device_id=DEVICE); ack(ctl, on.command_id, True)
    clock.advance(130); feed(clock, pump=True)
    ctl.tick(); ctl.tick(); ctl.tick()           # same instant
    assert sum(1 for p in actuator.sent if p["source"] == "SAFETY") == 1


# ------------------------------------------------------------------ emergency stop
def test_emergency_stop_stops_and_blocks_on_until_cleared(ctl, ready, clock, actuator):
    on = ctl.request(True, "USER", device_id=DEVICE); ack(ctl, on.command_id, True)
    results = ctl.emergency_stop(actor="op", reason="leak")
    assert results and actuator.sent[-1]["pump_state"] is False
    assert ctl.status(DEVICE)["emergency_stop_active"] is True
    assert ctl.request(True, "USER", device_id=DEVICE).reason == "emergency_stop_active"
    ack(ctl, actuator.sent[-1]["command_id"], False)
    ctl.clear_emergency_stop(actor="op")
    assert ctl.status(DEVICE)["safety_override_active"] is False
    assert event_log.count_events(ET.PUMP_EMERGENCY_STOP) == 1
    assert event_log.count_events(ET.PUMP_EMERGENCY_STOP_CLEARED) == 1


# ------------------------------------------------------------------ status/log completeness
def test_every_lifecycle_step_is_logged_with_command_id(ctl, ready):
    result = ctl.request(True, "USER", device_id=DEVICE, requested_by="api")
    ack(ctl, result.command_id, True)
    types = [e["event_type"] for e in event_log.query_events(command_id=result.command_id)["events"]]
    for expected in (ET.PUMP_COMMAND_REQUESTED, ET.PUMP_COMMAND_ACCEPTED, ET.PUMP_COMMAND_PUBLISHED,
                     ET.PUMP_COMMAND_ACKNOWLEDGED, ET.PUMP_COMMAND_CONFIRMED):
        assert expected in types


def test_status_without_device_is_honest(ctl):
    status = ctl.status()
    assert status["device_id"] is None and status["controller_status"] == "no_device"
    assert status["confirmation"] == "unknown" and status["is_confirmed"] is False
