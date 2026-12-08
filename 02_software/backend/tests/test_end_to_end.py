"""End-to-end, no hardware and no public broker.

simulator --MQTT--> subscriber (raw archive, validation, DB, lineage)
          --> control plane (AI, AUTO/MANUAL, Pump Controller)
          --MQTT command--> simulator --MQTT ack--> controller --> status / logs
"""

import json
import queue
from types import SimpleNamespace

import pytest

import subscriber
from database import database_manager, raw_database_manager
from helpers import DEVICE, FakeClock, seed_profile
from helpers_ai import REPO_MODELS
from services import event_log, lineage, settings_service
from services import event_types as ET
from services.ai_service import AiService
from services.mqtt_bus import InMemoryBroker
from services.runtime import Lease, build_control_plane
from simulators.scenarios import get_scenario
from simulators.station_runner import StationRunner
import dataclasses

TEL, PUMP, ACK = "e2e/telemetry", "e2e/pump", "e2e/ack"


class Rig:
    def __init__(self, tmp_path, monkeypatch, scenario="drying", mode="AUTO", assist=False, **station):
        storage = tmp_path / "storage"
        dirs = {n: storage / n for n in ("invalid", "failed", "reprocessed", "databases", "raw")}
        for d in dirs.values():
            d.mkdir(parents=True)
        monkeypatch.setattr(subscriber, "INVALID_DIR", dirs["invalid"])
        monkeypatch.setattr(subscriber, "FAILED_DIR", dirs["failed"])
        monkeypatch.setattr(subscriber, "REPROCESSED_DIR", dirs["reprocessed"])
        monkeypatch.setattr(subscriber, "PROCESSING_QUEUE", queue.Queue())
        monkeypatch.setattr(database_manager, "DATABASE_DIR", dirs["databases"])
        monkeypatch.setattr(raw_database_manager, "RAW_DATABASE_PATH", dirs["raw"] / "raw.db")
        database_manager.initialize_database()
        raw_database_manager.initialize_raw_database()
        subscriber.TELEMETRY_OBSERVERS.clear()

        self.clock = FakeClock()
        self.broker = InMemoryBroker()
        monkeypatch.setenv("MQTT_PUMP_TOPIC", PUMP)
        monkeypatch.setenv("MQTT_PUMP_ACK_TOPIC", ACK)

        seed_profile(max_runtime_s=300, min_off_s=20)
        settings_service.persist_mode(mode, actor="test")
        settings_service.set_manual_assist(assist, actor="test")
        self.models = REPO_MODELS

        self.ai = AiService(models_dir=self.models, strict_version=True, clock=self.clock)
        self.plane = build_control_plane(role="full", bus=self.broker.client("backend"), ai=self.ai,
                                         clock=self.clock, use_leases=False, tick_interval_s=3600)
        self.plane.start(register_observer=lambda cb: subscriber.register_telemetry_observer(cb))

        sc = get_scenario(scenario)
        sc = dataclasses.replace(sc, station=dataclasses.replace(sc.station, **station)) if station else sc
        self.runner = StationRunner(self.broker.client("sim"), sc, telemetry_topic=TEL, pump_topic=PUMP,
                                    ack_topic=ACK, clock=self.clock)
        self.runner.start()
        # the MQTT -> subscriber bridge (what paho does in production)
        ingest = self.broker.client("ingest"); ingest.connect()
        ingest.subscribe(TEL, lambda topic, raw: subscriber.on_message(
            None, None, SimpleNamespace(payload=raw, topic=topic)))

    def cycle(self, advance=10):
        self.clock.advance(advance)
        self.runner.publish_once(self.clock.now)
        self.broker.wait_idle()
        assert self.plane.dispatcher.drain()
        self.broker.wait_idle()

    def close(self):
        self.plane.stop(); self.broker.close(); subscriber.TELEMETRY_OBSERVERS.clear()


@pytest.fixture
def rig_factory(tmp_path, monkeypatch):
    rigs = []

    def make(**kw):
        rig = Rig(tmp_path, monkeypatch, **kw)
        rigs.append(rig)
        return rig
    yield make
    for rig in rigs:
        rig.close()


def test_auto_waters_dry_soil_and_stops_it_all_the_way_through(rig_factory):
    rig = rig_factory(scenario="drying", mode="AUTO", initial_moisture=45.0, evaporation_pct_per_min=8.0)
    ctl = rig.plane.controller

    for _ in range(12):                                   # soil dries to the start threshold: the Backend rule starts the pump
        rig.cycle()
        if ctl.status(DEVICE)["commanded_state"]:
            break
    status = ctl.status(DEVICE)
    assert status["commanded_state"] is True, "AUTO never started the pump"
    assert rig.runner.station.pump_state is True          # the simulated pump really turned on
    assert status["last_command"]["source"] == "AUTO" and status["last_command"]["status"] == "confirmed"
    assert status["is_confirmed"] is True

    for _ in range(40):                                   # moisture responds, then the Backend rule stops the pump at the stop threshold
        rig.cycle()
        if not ctl.status(DEVICE)["commanded_state"]:
            break
    status = ctl.status(DEVICE)
    assert status["commanded_state"] is False and rig.runner.station.pump_state is False
    assert status["is_confirmed"] is True and status["safety_override_active"] is False

    # every input has an explicit final state; nothing pending
    report = lineage.reconcile()
    assert report["fully_reconciled"] and report["by_state"]["SAVED_TO_DATASET"] == report["total"] > 5
    # the unified log tells the whole story, correlated by command id
    cmd_id = status["last_command"]["command_id"]
    chain = {e["event_type"] for e in event_log.query_events(command_id=cmd_id)["events"]}
    assert {ET.PUMP_COMMAND_REQUESTED, ET.PUMP_COMMAND_PUBLISHED, ET.PUMP_COMMAND_CONFIRMED} <= chain
    assert event_log.count_events(ET.AI_RECOMMENDATION) >= 2       # actual start and stop events (one per watering cycle, plan 10.3)
    assert rig.broker.callback_errors == []


def test_manual_mode_alerts_and_does_not_water_by_itself(rig_factory):
    rig = rig_factory(scenario="manual_no_response", mode="MANUAL", assist=False,
                      initial_moisture=40.0, evaporation_pct_per_min=10.0)
    for _ in range(8):
        rig.cycle()
    assert rig.runner.station.pump_state is False
    alerts = rig.plane.alerts.list(status="open", alert_type="WATERING_REQUIRED")
    assert len(alerts) == 1
    assert rig.plane.controller.status(DEVICE)["commanded_state"] is False


def test_manual_assist_waters_after_the_grace_period_end_to_end(rig_factory):
    rig = rig_factory(scenario="manual_no_response", mode="MANUAL", assist=True,
                      initial_moisture=40.0, evaporation_pct_per_min=10.0)
    for _ in range(6):
        rig.cycle()
    rig.clock.advance(70)                                 # start grace period is 60 s
    rig.cycle(advance=1)
    rig.plane.engine.tick(); rig.broker.wait_idle()
    assert rig.runner.station.pump_state is True
    command = rig.plane.controller.status(DEVICE)["last_command"]
    assert command["source"] == "MANUAL_ASSIST" and command["status"] == "confirmed"
    assert event_log.count_events(ET.MANUAL_ASSIST_ACTION) == 1


def test_stuck_pump_is_reported_not_celebrated(rig_factory):
    rig = rig_factory(scenario="drying", mode="MANUAL", pump_stuck=True)
    rig.cycle()
    result = rig.plane.controller.request(True, "USER", device_id=DEVICE)
    rig.broker.wait_idle()
    status = rig.plane.controller.status(DEVICE)
    assert result.accepted and status["is_confirmed"] is False
    assert status["confirmation"] in ("mismatch", "unconfirmed")


def test_stale_sensor_while_watering_stops_the_pump(rig_factory):
    rig = rig_factory(scenario="watering", mode="MANUAL")
    rig.cycle(); rig.cycle()
    rig.plane.controller.request(True, "USER", device_id=DEVICE)
    rig.broker.wait_idle()
    assert rig.runner.station.pump_state is True
    rig.clock.advance(120)                                # sensor silent for 2 minutes (limit 60 s)
    rig.plane.engine.tick(); rig.broker.wait_idle()
    assert rig.runner.station.pump_state is False
    stops = event_log.query_events(event_type=ET.PUMP_SAFETY_STOP)["events"]
    assert [e["status"] for e in stops] == ["stale_telemetry_while_on"] and stops[0]["severity"] == "critical"
    assert rig.plane.controller.status(DEVICE)["is_confirmed"] is True     # stop confirmed by the simulator


def test_only_one_process_may_own_control_or_ingestion(tmp_path):
    first, second = Lease("control", instance_id="a"), Lease("control", instance_id="b")
    assert first.acquire() and not second.acquire()
    assert first.renew()
    first.release()
    assert second.acquire()
    ingest_a, ingest_b = Lease("ingestion", instance_id="x"), Lease("ingestion", instance_id="y")
    assert ingest_a.acquire() and not ingest_b.acquire()
    stale = Lease("ingestion", instance_id="z", ttl_s=0.0, clock=lambda: 9_999_999_999.0)
    assert stale.acquire()                                # a dead holder's lease expires


def test_second_control_plane_runs_command_only(tmp_path):
    broker = InMemoryBroker()
    first = build_control_plane(role="full", bus=broker.client("a"), use_leases=True, ai=object(),
                                instance_id="proc-a")
    second = build_control_plane(role="full", bus=broker.client("b"), use_leases=True, ai=object(),
                                 instance_id="proc-b")
    assert first.start() is True and second.start() is False
    assert second.owns_control is False and first.describe()["control_lease"]["instance_id"]
    first.stop(); second.stop(); broker.close()
