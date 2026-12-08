"""Schema v2 is the single source of truth: model, database, API, simulator, AI mapping and
the firmware sample must all agree with schemas/telemetry.schema.json."""

import copy
import json
import queue
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

import subscriber
from database import database_manager, raw_database_manager
from helpers_ai import REPO_MODELS
from helpers_schema import BACKEND, load_schema, schema_errors, valid_message
from models.telemetry import SCHEMA_VERSION, Telemetry
from repositories import telemetry_repository as repository
from services import invalid_telemetry_processor as processor
from services import lineage
from simulators.scenarios import SCENARIOS
from simulators.station_runner import StationRunner
from services.mqtt_bus import InMemoryBroker
from helpers import FakeClock


def variant(change):
    message = copy.deepcopy(valid_message())
    change(message)
    return message


# name, message, accepted?
CASES = [
    ("valid", valid_message(), True),
    ("EC null", variant(lambda m: m["sensors"].update(soil_ec_us_cm=None)), True),
    ("NPK null", variant(lambda m: m["sensors"].update(nitrogen_mg_kg=None)), True),
    ("EC 0 and 20000", variant(lambda m: m["sensors"].update(soil_ec_us_cm=20000)), True),
    ("pH 0 and 14 (full scale)", variant(lambda m: m["sensors"].update(soil_ph=14)), True),
    ("temperature -40", variant(lambda m: m["sensors"].update(soil_temperature_c=-40)), True),
    ("temperature 80", variant(lambda m: m["sensors"].update(soil_temperature_c=80)), True),
    ("NPK 1999", variant(lambda m: m["sensors"].update(potassium_mg_kg=1999)), True),
    ("no schema_version", {k: v for k, v in valid_message().items() if k != "schema_version"}, False),
    ("schema_version 1", variant(lambda m: m.update(schema_version=1)), False),
    ("schema_version 3", variant(lambda m: m.update(schema_version=3)), False),
    ("EC missing", variant(lambda m: m["sensors"].pop("soil_ec_us_cm")), False),
    ("EC 20001", variant(lambda m: m["sensors"].update(soil_ec_us_cm=20001)), False),
    ("EC negative", variant(lambda m: m["sensors"].update(soil_ec_us_cm=-1)), False),
    ("EC as string", variant(lambda m: m["sensors"].update(soil_ec_us_cm="1200")), False),
    ("pH 14.5", variant(lambda m: m["sensors"].update(soil_ph=14.5)), False),
    ("pH negative", variant(lambda m: m["sensors"].update(soil_ph=-0.1)), False),
    ("moisture null", variant(lambda m: m["sensors"].update(soil_moisture_pct=None)), False),
    ("moisture 100.5", variant(lambda m: m["sensors"].update(soil_moisture_pct=100.5)), False),
    ("temperature 81", variant(lambda m: m["sensors"].update(soil_temperature_c=81)), False),
    ("temperature -41", variant(lambda m: m["sensors"].update(soil_temperature_c=-41)), False),
    ("NPK 2000", variant(lambda m: m["sensors"].update(nitrogen_mg_kg=2000)), False),
    ("extra sensor field", variant(lambda m: m["sensors"].update(soil_humidity=40)), False),
    ("extra root field", variant(lambda m: m.update(extra=1)), False),
    ("pump_state string", variant(lambda m: m["actuators"].update(pump_state="on")), False),
    ("timestamp 0", variant(lambda m: m.update(timestamp=0)), False),
    ("empty device id", variant(lambda m: m.update(device_id="")), False),
    ("moisture bool", variant(lambda m: m["sensors"].update(soil_moisture_pct=True)), False),
]


@pytest.mark.parametrize("name,message,accepted", CASES)
def test_model_and_json_schema_agree(name, message, accepted):
    schema_ok = not schema_errors(message)
    try:
        Telemetry.model_validate(message)
        model_ok = True
    except ValueError:
        model_ok = False
    assert schema_ok == accepted, f"JSON schema verdict differs for {name}"
    assert model_ok == accepted, f"Pydantic model verdict differs for {name}"


def test_schema_declares_version_and_the_ntp_time_source():
    schema = load_schema()
    assert schema["x-schema-version"] == SCHEMA_VERSION == 2
    assert schema["properties"]["schema_version"]["const"] == 2
    timestamp = schema["properties"]["timestamp"]
    assert "NTP" in timestamp["x-source"] and "first successful NTP sync" in timestamp["x-validity"]
    assert (BACKEND / "schemas" / "telemetry.v1.schema.json").exists()        # kept for history


def test_every_sensor_has_unit_and_source_metadata():
    for name, spec in load_schema()["properties"]["sensors"]["properties"].items():
        assert spec["x-unit"] and spec["x-source"], name
    ec = load_schema()["properties"]["sensors"]["properties"]["soil_ec_us_cm"]
    assert "NOT divided by 10" in ec["x-hardware-conversion"]


def test_ai_feature_contract_only_uses_telemetry_the_schema_defines():
    schema_sensors = set(load_schema()["properties"]["sensors"]["properties"])
    assert {"moisture", "temperature"} <= schema_sensors
    for model in ("time_to_start", "moisture_forecast_no_irrigation"):
        contract = json.loads((REPO_MODELS / model / "1.0.0" / "feature_contract.json").read_text())
        allowed = {"soil_moisture_pct", "soil_temperature_c", "pump_state", "moisture_change_5m", "moisture_change_15m",
                   "moisture_rate_5m_pct_per_min", "moisture_rate_15m_pct_per_min", "minutes_since_last_watering",
                   "no_watering_in_history", "pump_state_duration_min", "pump_state_duration_censored",
                   "margin_to_start_pct", "trend_eta_min"}
        assert set(contract["features"]) <= allowed, model



@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_simulator_scenarios_publish_schema_valid_messages(name):
    clock = FakeClock()
    broker = InMemoryBroker()
    runner = StationRunner(broker.client("sim"), SCENARIOS[name], telemetry_topic="t", pump_topic="p",
                           ack_topic="a", clock=clock)
    runner.start()
    published = []
    for _ in range(7):
        published += runner.publish_once(clock.advance(5))
    broker.close()
    if name == "invalid_sensor":                                  # these scenarios break the schema on purpose
        assert any(schema_errors(m) for m in published)
        return
    assert published or name in ("stale_sensor", "mqtt_disconnect")
    for message in published:
        assert schema_errors(message) == [], (name, message)


def test_ec_and_npk_unavailable_scenarios_send_null_not_zero():
    clock = FakeClock()
    broker = InMemoryBroker()
    runner = StationRunner(broker.client("sim"), SCENARIOS["ec_unavailable"], telemetry_topic="t",
                           pump_topic="p", ack_topic="a", clock=clock)
    runner.start()
    sensors = runner.publish_once(clock.advance(5))[0]["sensors"]
    broker.close()
    assert sensors["soil_ec_us_cm"] is None and sensors["nitrogen_mg_kg"] == 40.0


# ------------------------------------------------------------------ database migration
def make_pre_v2_database(directory: Path) -> Path:
    path = directory / "telemetry_20260101_000000.db"
    conn = sqlite3.connect(str(path))
    conn.execute("""CREATE TABLE telemetry (
        id INTEGER PRIMARY KEY AUTOINCREMENT, device_id TEXT NOT NULL, timestamp INTEGER NOT NULL,
        soil_moisture_pct REAL NOT NULL, soil_temperature_c REAL NOT NULL, soil_ph REAL NOT NULL,
        nitrogen_mg_kg REAL, phosphorus_mg_kg REAL, potassium_mg_kg REAL,
        pump_state INTEGER NOT NULL CHECK (pump_state IN (0, 1)), UNIQUE (device_id, timestamp))""")
    conn.execute("INSERT INTO telemetry (device_id, timestamp, soil_moisture_pct, soil_temperature_c, soil_ph, "
                 "pump_state) VALUES ('old-dev', 1000, 41.0, 22.0, 6.5, 0)")
    conn.commit(); conn.close()
    return path


def test_existing_database_gets_the_ec_column_and_old_rows_read_as_unavailable(tmp_path, monkeypatch):
    directory = tmp_path / "dbs"; directory.mkdir()
    monkeypatch.setattr(database_manager, "DATABASE_DIR", directory)
    path = make_pre_v2_database(directory)

    repository.save_telemetry(Telemetry.model_validate(valid_message()))      # triggers the migration

    columns = {r[1] for r in sqlite3.connect(str(path)).execute("PRAGMA table_info(telemetry)")}
    assert "soil_ec_us_cm" in columns
    rows = {r["device_id"]: r for r in repository.get_latest_telemetry(limit=10)}
    assert rows["old-dev"]["soil_ec_us_cm"] is None and rows["esp32_station_01"]["soil_ec_us_cm"] == 1200

    from api.routes.telemetry_routes import _to_record
    record = _to_record(dict(rows["old-dev"], database_file="x.db"))
    assert record.sensors.soil_ec_us_cm is None and record.schema_version == 2


def test_duplicate_and_conflict_now_consider_ec(tmp_path, monkeypatch):
    directory = tmp_path / "dbs"; directory.mkdir()
    monkeypatch.setattr(database_manager, "DATABASE_DIR", directory)
    reading = Telemetry.model_validate(valid_message())
    assert repository.save_telemetry(reading) != "duplicate"
    assert repository.save_telemetry(reading) == "duplicate"
    other = Telemetry.model_validate(variant(lambda m: m["sensors"].update(soil_ec_us_cm=1300)))
    with pytest.raises(repository.TelemetryConflictError):
        repository.save_telemetry(other)


def test_stored_ec_round_trips_through_the_repository(tmp_path, monkeypatch):
    directory = tmp_path / "dbs"; directory.mkdir()
    monkeypatch.setattr(database_manager, "DATABASE_DIR", directory)
    repository.save_telemetry(Telemetry.model_validate(variant(lambda m: m["sensors"].update(soil_ec_us_cm=None))))
    assert repository.get_latest_telemetry(limit=1)[0]["soil_ec_us_cm"] is None


# ------------------------------------------------------------------ pre-v2 messages
def test_normaliser_upgrades_a_pre_v2_message_with_ec_null():
    old = {k: v for k, v in valid_message().items() if k != "schema_version"}
    del old["sensors"]["soil_ec_us_cm"]
    upgraded = processor.normalize_payload(old)
    assert upgraded["schema_version"] == 2 and upgraded["sensors"]["soil_ec_us_cm"] is None
    Telemetry.model_validate(upgraded)


def test_normaliser_never_touches_a_declared_version_and_maps_ec_aliases():
    declared = variant(lambda m: m.update(schema_version=3))
    assert processor.normalize_payload(declared)["schema_version"] == 3
    legacy = {"deviceId": "d", "timestamp": 1_790_000_000,
              "sensors": {"soil_moisture": 40, "soil_temperature": 20, "ec": 900, "soil_ph": 6.5},
              "actuators": {"pumpState": False}}
    assert processor.normalize_payload(legacy)["sensors"]["soil_ec_us_cm"] == 900


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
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
    monkeypatch.setattr(processor, "INVALID_DIR", dirs["invalid"])
    monkeypatch.setattr(processor, "REPROCESSED_DIR", dirs["reprocessed"])
    database_manager.initialize_database(); raw_database_manager.initialize_raw_database()
    return dirs


def test_a_pre_v2_device_keeps_working_through_the_repair_path(pipeline):
    old = {k: v for k, v in valid_message().items() if k != "schema_version"}
    del old["sensors"]["soil_ec_us_cm"]
    subscriber.on_message(None, None, SimpleNamespace(payload=json.dumps(old).encode(), topic="t"))
    assert lineage.list_lineage()["items"][0]["state"] == "QUEUED_FOR_REPAIR"
    for file_path, line, raw in list(processor.iter_pending_records()):
        processor.process_invalid_record(file_path, line, raw)
    item = lineage.list_lineage()["items"][0]
    assert item["state"] == "REPAIR_SAVED_TO_DATASET" and item["in_main_dataset"]
    assert repository.get_latest_telemetry(limit=1)[0]["soil_ec_us_cm"] is None


def test_a_v2_message_is_saved_directly_with_ec(pipeline):
    subscriber.on_message(None, None, SimpleNamespace(payload=json.dumps(valid_message()).encode(), topic="t"))
    assert lineage.list_lineage()["items"][0]["state"] == "SAVED_TO_DATASET"
    assert repository.get_latest_telemetry(limit=1)[0]["soil_ec_us_cm"] == 1200


# ------------------------------------------------------------------ firmware sample (added with the firmware)
FIRMWARE_FIXTURES = BACKEND.parents[1] / "01_hardware" / "firmware" / "test" / "fixtures"


def test_messages_generated_by_the_firmware_are_accepted_by_the_backend():
    samples = sorted(FIRMWARE_FIXTURES.glob("telemetry_*.json")) if FIRMWARE_FIXTURES.exists() else []
    if not samples:
        pytest.skip("no firmware fixtures present")
    for path in samples:
        message = json.loads(path.read_text(encoding="utf-8"))
        assert schema_errors(message) == [], path.name
        Telemetry.model_validate(message)


def test_firmware_pump_acknowledgements_have_the_shape_the_controller_and_simulator_use():
    from simulators.esp32_station import SimulatedStation
    samples = sorted(FIRMWARE_FIXTURES.glob("pump_ack_*.json")) if FIRMWARE_FIXTURES.exists() else []
    if not samples:
        pytest.skip("no firmware fixtures present")
    reference = SimulatedStation().handle_command(
        {"command_id": "c", "device_id": "esp32_station_01", "pump_state": True}, 1_790_000_000)
    for path in samples:
        ack = json.loads(path.read_text(encoding="utf-8"))
        assert set(ack) == set(reference), path.name
        assert ack["result"] in ("accepted", "rejected") and isinstance(ack["reported_state"], bool)
        assert isinstance(ack["timestamp"], int) and (ack["reason"] is None or isinstance(ack["reason"], str))
