"""AI plan stage 03: Telemetry audit.

What this PROVES: messages produced by the simulators are complete Schema v2 and, pushed through the REAL
backend ingestion code (raw archive -> validation -> SQLite storage -> repository read), come back identical.
What it does NOT prove: the network hop (a real MQTT broker) and the physical ESP32. Those need a live run;
see docs/ai_plan/STAGE_03_TELEMETRY_AUDIT.md.
"""

import csv
import json
import math
import re
import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError

import subscriber
from ai_dataset_simulator.matrix import DatasetConfig, plan_experiments
from ai_dataset_simulator.engine import run_experiment
from ai_dataset_simulator.writer import _write_csv, build_dataset
from database import raw_database_manager
from models.telemetry import SCHEMA_VERSION, Telemetry
from repositories.telemetry_repository import get_telemetry_by_device
from simulators.esp32_station import SimulatedStation
from simulators.scenarios import SCENARIOS
from tests.test_ingestion_pipeline import pipeline, reading, send  # noqa: F401  (pipeline is a fixture)

BACKEND = Path(__file__).resolve().parents[1]
SENSORS = ("soil_moisture_pct", "soil_temperature_c", "soil_ec_us_cm", "soil_ph",
           "nitrogen_mg_kg", "phosphorus_mg_kg", "potassium_mg_kg")
NULLABLE = {"soil_ec_us_cm", "nitrogen_mg_kg", "phosphorus_mg_kg", "potassium_mg_kg"}
# field -> (unit, lowest allowed, highest allowed) as documented in plan section 5.1 / the schema
UNITS = {
    "soil_moisture_pct": ("%", 0, 100), "soil_temperature_c": ("degC", -40, 80),
    "soil_ec_us_cm": ("uS/cm", 0, 20000), "soil_ph": ("pH", 0, 14),
    "nitrogen_mg_kg": ("mg/kg", 0, 1999), "phosphorus_mg_kg": ("mg/kg", 0, 1999),
    "potassium_mg_kg": ("mg/kg", 0, 1999),
}
PHYSICAL_SCENARIOS = ("normal", "drying", "watering", "auto_recommend_on", "auto_recommend_off")
SMALL = DatasetConfig(experiments_per_scenario=2, duration_min=150)


def message(row):
    """The exact JSON message a station would publish for one dataset row."""
    return {
        "schema_version": row["schema_version"], "device_id": row["device_id"], "timestamp": row["timestamp"],
        "sensors": {k: row[k] for k in SENSORS}, "actuators": {"pump_state": row["pump_state"]},
    }


def station_messages(name, n=40):
    station = SimulatedStation(SCENARIOS[name].station)
    out, now = [], 1_790_000_000
    for _ in range(n):
        out.append(station.telemetry(now))
        now += 5
        station.step(5)
    return out


# ---------------------------------------------------------------- completeness of what the simulators emit
@pytest.mark.parametrize("name", PHYSICAL_SCENARIOS)
def test_main_simulator_emits_complete_schema_v2(name):
    stamps = []
    for payload in station_messages(name):
        assert set(payload) == {"schema_version", "device_id", "timestamp", "sensors", "actuators"}
        assert payload["schema_version"] == SCHEMA_VERSION == 2
        assert set(payload["sensors"]) == set(SENSORS) and set(payload["actuators"]) == {"pump_state"}
        assert all(payload["sensors"][k] is not None for k in SENSORS)
        assert isinstance(payload["actuators"]["pump_state"], bool)
        Telemetry.model_validate(payload)
        stamps.append(payload["timestamp"])
    assert all(b > a for a, b in zip(stamps, stamps[1:]))


def test_dataset_generator_emits_complete_schema_v2_with_advancing_timestamps():
    for spec in plan_experiments(SMALL):
        res = run_experiment(spec)
        assert res.summary["rejected_messages"] == 0 and res.summary["timestamps_strictly_increasing"]
        for row in res.rows:
            assert row["schema_version"] == 2
            assert all(row[k] is not None for k in SENSORS) and isinstance(row["pump_state"], bool)
            for field, (_, lo, hi) in UNITS.items():
                assert lo <= row[field] <= hi, (field, row[field])


# ---------------------------------------------------------------- ranges, units and null handling
@pytest.mark.parametrize("field", SENSORS)
def test_every_metric_enforces_its_documented_range(field):
    _, lo, hi = UNITS[field]

    def with_value(value):
        m = message(run_experiment(plan_experiments(SMALL)[0]).rows[0])
        m["sensors"][field] = value
        return m

    Telemetry.model_validate(with_value(lo)), Telemetry.model_validate(with_value(hi))
    for outside in (lo - 0.01, hi + 0.01):
        with pytest.raises(ValidationError):
            Telemetry.model_validate(with_value(outside))
    for junk in ("5", True, float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            Telemetry.model_validate(with_value(junk))


@pytest.mark.parametrize("field", SENSORS)
def test_null_is_allowed_only_where_the_schema_says_so(field):
    m = message(run_experiment(plan_experiments(SMALL)[0]).rows[0])
    m["sensors"][field] = None
    if field in NULLABLE:
        Telemetry.model_validate(m)
    else:
        with pytest.raises(ValidationError):
            Telemetry.model_validate(m)


@pytest.mark.parametrize("name,fields", [("npk_unavailable", ("nitrogen_mg_kg", "phosphorus_mg_kg", "potassium_mg_kg")),
                                         ("ec_unavailable", ("soil_ec_us_cm",))])
def test_unavailable_sensors_are_null_never_zero_at_the_source(name, fields):
    for payload in station_messages(name, 5):
        assert all(payload["sensors"][f] is None for f in fields)
        Telemetry.model_validate(payload)


def test_missing_or_extra_fields_are_rejected():
    base = message(run_experiment(plan_experiments(SMALL)[0]).rows[0])
    for field in SENSORS:
        broken = json.loads(json.dumps(base))
        del broken["sensors"][field]
        with pytest.raises(ValidationError):
            Telemetry.model_validate(broken)
    for top in ("schema_version", "device_id", "timestamp", "actuators"):
        broken = json.loads(json.dumps(base))
        del broken[top]
        with pytest.raises(ValidationError):
            Telemetry.model_validate(broken)
    extra = json.loads(json.dumps(base))
    extra["sensors"]["soil_humidity"] = 40
    with pytest.raises(ValidationError):
        Telemetry.model_validate(extra)


# ---------------------------------------------------------------- published == received == stored
def stored_rows(device):
    return sorted(get_telemetry_by_device(device, limit=10_000), key=lambda r: r["timestamp"])


def test_dataset_messages_are_stored_exactly_as_published(pipeline):  # noqa: F811
    rows = run_experiment(plan_experiments(SMALL)[0]).rows[:80]
    for row in rows:
        send(message(row))
    stored = stored_rows(rows[0]["device_id"])
    assert len(stored) == len(rows)
    for sent, got in zip(rows, stored):
        assert got["device_id"] == sent["device_id"] and got["timestamp"] == sent["timestamp"]
        for k in SENSORS:
            assert got[k] == sent[k], (k, sent["timestamp"])
        assert bool(got["pump_state"]) is sent["pump_state"]


def test_every_published_message_is_archived_raw_byte_for_byte(pipeline):  # noqa: F811
    rows = run_experiment(plan_experiments(SMALL)[1]).rows[:25]
    payloads = [json.dumps(message(r)).encode() for r in rows]
    for p in payloads:
        send(p)
    raw_rows = []
    for path in raw_database_manager.get_raw_database_paths():
        conn = sqlite3.connect(path)
        raw_rows += conn.execute("SELECT raw_payload, validation_status, processing_status FROM raw_telemetry ORDER BY id").fetchall()
        conn.close()
    assert [bytes(r[0]) for r in raw_rows] == payloads
    assert {(r[1], r[2]) for r in raw_rows} == {("valid", "saved")}


def test_pump_state_true_and_false_are_both_stored_correctly(pipeline):  # noqa: F811
    rows = [r for r in run_experiment([s for s in plan_experiments(SMALL) if s.scenario == "watering"][0]).rows]
    assert {r["pump_state"] for r in rows} == {True, False}
    for r in rows[:60]:
        send(message(r))
    for sent, got in zip(rows[:60], stored_rows(rows[0]["device_id"])):
        assert bool(got["pump_state"]) is sent["pump_state"]


def test_null_metrics_are_stored_as_null_and_never_become_zero(pipeline):  # noqa: F811
    for name in ("npk_unavailable", "ec_unavailable"):
        for payload in station_messages(name, 4):
            payload["device_id"] = f"audit-{name}"
            send(payload)
    for row in stored_rows("audit-npk_unavailable"):
        assert row["nitrogen_mg_kg"] is None and row["phosphorus_mg_kg"] is None and row["potassium_mg_kg"] is None
        assert row["soil_ec_us_cm"] is not None
    for row in stored_rows("audit-ec_unavailable"):
        assert row["soil_ec_us_cm"] is None and row["nitrogen_mg_kg"] is not None


def test_csv_dataset_round_trips_through_real_ingestion(pipeline, tmp_path):  # noqa: F811
    run = build_dataset(SMALL, tmp_path, "audit")
    with (run / "raw_telemetry.csv").open(newline="") as fh:
        csv_rows = [r for r in csv.DictReader(fh) if r["experiment_id"] == "exp-0003"][:60]
    for r in csv_rows:
        send({"schema_version": int(r["schema_version"]), "device_id": r["device_id"], "timestamp": int(r["timestamp"]),
              "sensors": {k: float(r[k]) for k in SENSORS}, "actuators": {"pump_state": r["pump_state"] == "true"}})
    for r, got in zip(csv_rows, stored_rows(csv_rows[0]["device_id"])):
        assert got["timestamp"] == int(r["timestamp"])
        assert all(got[k] == float(r[k]) for k in SENSORS)
        assert bool(got["pump_state"]) == (r["pump_state"] == "true")


def test_an_empty_csv_cell_is_null_not_zero(tmp_path):
    path = tmp_path / "x.csv"
    _write_csv(path, ["a", "b"], [{"a": None, "b": 0}, {"a": 0.0, "b": None}])
    assert path.read_text().splitlines() == ["a,b", ",0", "0.0,"]


# ---------------------------------------------------------------- device identity
def firmware_device_id():
    config_h = BACKEND.parents[1] / "01_hardware" / "firmware" / "include" / "config.h"
    if not config_h.exists():
        pytest.skip("firmware config.h not in this checkout")
    return re.search(r'#define\s+DEVICE_ID\s+"([^"]+)"', config_h.read_text()).group(1)


def test_dataset_generator_uses_its_own_device_id_not_the_real_stations():
    real = firmware_device_id()
    ids = {s.device_id for s in plan_experiments(SMALL)}
    assert ids == {"ai_dataset_sim_01"} and real not in ids


def test_finding_main_simulator_defaults_to_the_real_station_id():
    """FINDING (not a code change; plan rule 2): the main simulator's default device id equals the firmware's.

    Always start it with --device-id / SIM_DEVICE_ID when a real station may be on the same broker."""
    assert SCENARIOS["normal"].station.device_id == firmware_device_id()
