"""The full simulator: canonical payloads, plant dynamics, pump protocol, scenarios, round trip."""

import json

import pytest

from helpers import DEVICE, FakeClock, seed_profile
from models.telemetry import Telemetry
from services import device_state, settings_service
from services.decision_engine import DecisionEngine
from services.alert_service import AlertService
from services.mqtt_actuator import MqttActuator
from services.mqtt_bus import InMemoryBroker
from services.pump_controller import ControllerConfig, PumpController
from simulators.esp32_station import SimulatedStation, StationConfig
from simulators.scenarios import SCENARIOS, get_scenario
from simulators.station_runner import StationRunner

NOW = 1_790_000_000.0


def station(**kw):
    return SimulatedStation(StationConfig(noise_pct=0.0, **kw))


# ------------------------------------------------------------------ payload contract
def test_payload_passes_the_canonical_model():
    payload = station().telemetry(NOW)
    parsed = Telemetry.model_validate(payload)
    assert parsed.device_id == "esp32_station_01"
    assert set(payload) == {"schema_version", "device_id", "timestamp", "sensors", "actuators"}
    assert set(payload["sensors"]) == {"soil_moisture_pct", "soil_temperature_c", "soil_ec_us_cm", "soil_ph",
                                       "nitrogen_mg_kg", "phosphorus_mg_kg", "potassium_mg_kg"}
    assert payload["sensors"]["nitrogen_mg_kg"] == 40.0 and payload["actuators"]["pump_state"] is False


def test_npk_null_is_published_as_null_not_zero():
    payload = station(npk=None).telemetry(NOW)
    assert payload["sensors"]["nitrogen_mg_kg"] is None
    assert Telemetry.model_validate(payload)


def test_timestamps_are_unique_and_increasing_even_for_the_same_instant():
    s = station()
    stamps = [s.telemetry(NOW)["timestamp"] for _ in range(4)] + [s.telemetry(NOW - 100)["timestamp"]]
    assert stamps == sorted(set(stamps)) and stamps[0] == int(NOW)


def test_deterministic_with_seed_and_different_without():
    def run(seed):
        s = SimulatedStation(StationConfig(seed=seed, noise_pct=0.5))
        for _ in range(10):
            s.step(5)
        return round(s.moisture, 6)
    assert run(7) == run(7) and run(7) != run(8)


# ------------------------------------------------------------------ plant dynamics
def test_moisture_falls_when_idle_and_rises_when_watering():
    s = station(initial_moisture=50.0, evaporation_pct_per_min=1.0, watering_gain_pct_per_min=6.0)
    s.step(60)
    assert s.moisture == pytest.approx(49.0 - 0.0, abs=0.05) or s.moisture < 50.0
    idle = s.moisture
    s.pump_state = True
    s.step(60)
    assert s.moisture > idle


def test_watering_slows_near_saturation_and_is_clamped():
    s = station(initial_moisture=99.0, watering_gain_pct_per_min=50.0, initial_pump_state=True)
    for _ in range(50):
        s.step(30)
    assert 99.0 <= s.moisture <= 100.0
    dry = station(initial_moisture=0.5, evaporation_pct_per_min=50.0)
    dry.step(120)
    assert dry.moisture == 0.0


# ------------------------------------------------------------------ pump protocol
def cmd(**kw):
    base = {"command_id": "c1", "device_id": DEVICE, "pump_state": True,
            "issued_at": int(NOW), "expires_at": int(NOW) + 30, "source": "USER"}
    base.update(kw)
    return base


def test_valid_command_changes_state_and_acks_with_reported_state():
    s = station()
    ack = s.handle_command(cmd(), NOW)
    assert ack["result"] == "accepted" and ack["reported_state"] is True and ack["command_id"] == "c1"
    assert s.pump_state is True and s.telemetry(NOW)["actuators"]["pump_state"] is True


def test_expired_command_is_rejected_and_not_applied():
    s = station()
    ack = s.handle_command(cmd(expires_at=int(NOW) - 1), NOW)
    assert ack["result"] == "rejected" and ack["reason"] == "expired" and s.pump_state is False


def test_invalid_commands_are_ignored_or_rejected():
    s = station()
    assert s.handle_command("junk", NOW) is None
    assert s.handle_command({"pump_state": True}, NOW) is None                      # no command_id
    assert s.handle_command(cmd(device_id="other"), NOW) is None                    # not for this station
    assert s.handle_command(cmd(pump_state="yes"), NOW)["result"] == "rejected"
    assert s.pump_state is False


def test_duplicate_delivery_is_answered_identically_and_applied_once():
    s = station()
    first = s.handle_command(cmd(), NOW)
    s.pump_state = False                       # something else changed it meanwhile
    again = s.handle_command(cmd(), NOW)
    assert again == first and s.pump_state is False and len(s.state_changes) == 1


def test_stuck_pump_accepts_but_reports_the_truth():
    s = station(pump_stuck=True)
    ack = s.handle_command(cmd(), NOW)
    assert ack["result"] == "accepted" and ack["reported_state"] is False and s.pump_state is False


def test_dropped_ack_still_applies_command():
    s = station(drop_acks=True)
    assert s.handle_command(cmd(), NOW) is None and s.pump_state is True


# ------------------------------------------------------------------ scenarios
def make_runner(name, clock=None, **kw):
    broker = InMemoryBroker()
    runner = StationRunner(broker.client("sim"), get_scenario(name),
                           telemetry_topic="t/tel", pump_topic="t/pump", ack_topic="t/ack",
                           clock=clock or FakeClock(), **kw)
    runner.start()
    return runner, broker


def test_every_documented_scenario_exists():
    expected = {"normal", "drying", "watering", "manual_no_response", "manual_user_on", "manual_user_off",
                "auto_recommend_on", "auto_recommend_off", "low_confidence", "stale_sensor", "invalid_sensor",
                "npk_unavailable", "mqtt_disconnect", "duplicate", "conflict", "burst"}
    assert expected <= set(SCENARIOS)
    with pytest.raises(ValueError):
        get_scenario("nope")


@pytest.mark.parametrize("name", ["normal", "drying", "watering", "manual_no_response", "manual_user_on",
                                  "manual_user_off", "auto_recommend_on", "auto_recommend_off",
                                  "low_confidence", "npk_unavailable"])
def test_clean_scenarios_publish_valid_telemetry(name):
    clock = FakeClock(); runner, broker = make_runner(name, clock)
    for _ in range(4):
        for payload in runner.publish_once(clock.advance(5)):
            Telemetry.model_validate(payload)
    broker.close()


def test_drying_scenario_actually_dries_and_watering_scenario_rises():
    clock = FakeClock(); dry, b1 = make_runner("drying", clock)
    wet, b2 = make_runner("watering", clock)
    first_dry = dry.publish_once(clock.now)[0]["sensors"]["soil_moisture_pct"]
    first_wet = wet.publish_once(clock.now)[0]["sensors"]["soil_moisture_pct"]
    for _ in range(6):
        clock.advance(10)
        d, w = dry.publish_once(clock.now)[0], wet.publish_once(clock.now)[0]
    assert d["sensors"]["soil_moisture_pct"] < first_dry
    assert w["sensors"]["soil_moisture_pct"] > first_wet and w["actuators"]["pump_state"] is True
    b1.close(); b2.close()


def test_stale_scenario_stops_publishing():
    clock = FakeClock(); runner, broker = make_runner("stale_sensor", clock)
    counts = [len(runner.publish_once(clock.advance(5))) for _ in range(6)]
    assert counts == [1, 1, 1, 0, 0, 0]
    broker.close()


def test_invalid_scenario_produces_invalid_and_incomplete_payloads():
    clock = FakeClock(); runner, broker = make_runner("invalid_sensor", clock)
    bad = 0
    for _ in range(10):
        for payload in runner.publish_once(clock.advance(5)):
            try:
                Telemetry.model_validate(payload)
            except ValueError:
                bad += 1
    assert bad >= 4
    broker.close()


def test_duplicate_conflict_and_burst_scenarios():
    clock = FakeClock()
    dup, b1 = make_runner("duplicate", clock)
    a, b = dup.publish_once(clock.advance(5))
    assert a == b
    con, b2 = make_runner("conflict", clock)
    x, y = con.publish_once(clock.advance(5))
    assert x["device_id"] == y["device_id"] and x["timestamp"] == y["timestamp"] and x != y
    bur, b3 = make_runner("burst", clock)
    batch = bur.publish_once(clock.advance(5))
    assert len(batch) == 50 and len({p["timestamp"] for p in batch}) == 50
    for broker in (b1, b2, b3):
        broker.close()


def test_mqtt_disconnect_scenario_drops_then_resumes():
    clock = FakeClock(); runner, broker = make_runner("mqtt_disconnect", clock)
    counts = [len(runner.publish_once(clock.advance(5))) for _ in range(11)]
    assert counts[:5] == [1] * 5                       # connected
    assert counts[5:8] == [0, 0, 0]                    # cycles 6-8: nothing leaves the station
    assert counts[8:] == [1, 1, 1]                     # reconnected
    broker.close()


# ------------------------------------------------------------------ full round trip (no hardware, no public broker)
def test_pump_command_round_trip_through_broker_controller_and_engine():
    clock = FakeClock()
    broker = InMemoryBroker()
    seed_profile()
    settings_service.persist_mode("MANUAL", actor="test")

    runner = StationRunner(broker.client("sim"), get_scenario("manual_no_response"),
                           telemetry_topic="t/tel", pump_topic="t/pump", ack_topic="t/ack", clock=clock)
    runner.start()

    backend = broker.client("backend"); backend.connect()
    actuator = MqttActuator(backend, "t/pump", "t/ack")
    controller = PumpController(actuator, clock=clock, config=ControllerConfig(ack_timeout_s=10))
    actuator.listen_for_acks(controller.handle_ack)

    from helpers_ai import FakeAi
    no_ai = FakeAi()
    no_ai.fail()

    engine = DecisionEngine(controller=controller, ai=no_ai, alerts=AlertService(clock), clock=clock)
    backend.subscribe("t/tel", lambda t, raw: engine.on_telemetry(
        device_state.TelemetrySnapshot.from_dict(Telemetry.model_validate(json.loads(raw)).model_dump(),
                                                 received_ts=clock.now)))

    runner.publish_once(clock.now); broker.wait_idle()
    clock.advance(5); runner.publish_once(clock.now); broker.wait_idle()
    dry = runner.station.moisture

    result = controller.request(True, "USER", device_id=DEVICE)
    assert result.accepted
    broker.wait_idle()
    command = controller.get_command(result.command_id)
    assert runner.station.pump_state is True
    assert command["status"] == "confirmed" and command["ack_result"] == "accepted"      # ack carried the state

    for _ in range(6):                                                                    # moisture responds
        clock.advance(10); runner.publish_once(clock.now); broker.wait_idle()
    status = controller.status(DEVICE)
    assert runner.station.moisture > dry
    assert status["reported_state"] is True and status["is_confirmed"] is True

    off = controller.request(False, "USER", device_id=DEVICE)
    broker.wait_idle()
    assert runner.station.pump_state is False
    assert controller.get_command(off.command_id)["status"] == "confirmed"
    assert broker.callback_errors == []
    broker.close()


def test_simulated_fault_pump_stuck_is_exposed_as_mismatch_not_success():
    clock = FakeClock(); broker = InMemoryBroker()
    seed_profile(); settings_service.persist_mode("MANUAL")
    scenario = get_scenario("manual_no_response")
    import dataclasses
    scenario = dataclasses.replace(scenario, station=dataclasses.replace(scenario.station, pump_stuck=True))
    runner = StationRunner(broker.client("sim"), scenario, telemetry_topic="t/tel", pump_topic="t/pump",
                           ack_topic="t/ack", clock=clock)
    runner.start()
    backend = broker.client("backend"); backend.connect()
    actuator = MqttActuator(backend, "t/pump", "t/ack")
    controller = PumpController(actuator, clock=clock)
    actuator.listen_for_acks(controller.handle_ack)
    for p in runner.publish_once(clock.now):
        device_state.upsert(device_state.TelemetrySnapshot.from_dict(p, received_ts=clock.now))
    result = controller.request(True, "USER", device_id=DEVICE)
    broker.wait_idle()
    status = controller.status(DEVICE)
    assert controller.get_command(result.command_id)["status"] == "acknowledged"   # NOT confirmed
    assert status["is_confirmed"] is False and status["confirmation"] == "mismatch"
    broker.close()
