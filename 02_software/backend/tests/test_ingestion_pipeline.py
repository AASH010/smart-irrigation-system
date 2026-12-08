"""Subscriber -> lineage/event log -> repair & recovery workers -> control observer."""

import json
import queue
from types import SimpleNamespace

import pytest

import subscriber
from database import database_manager, raw_database_manager
from repositories.telemetry_repository import get_latest_telemetry
from services import event_log, lineage, telemetry_recovery_service as recovery
from services import invalid_telemetry_processor as processor
from services import event_types as ET

TOPIC = "t/telemetry"


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    storage = tmp_path / "storage"
    dirs = {name: storage / name for name in ("invalid", "failed", "reprocessed", "databases", "raw")}
    for directory in dirs.values():
        directory.mkdir(parents=True)

    monkeypatch.setattr(subscriber, "STORAGE_DIR", storage)
    monkeypatch.setattr(subscriber, "INVALID_DIR", dirs["invalid"])
    monkeypatch.setattr(subscriber, "FAILED_DIR", dirs["failed"])
    monkeypatch.setattr(subscriber, "REPROCESSED_DIR", dirs["reprocessed"])
    monkeypatch.setattr(subscriber, "PROCESSING_QUEUE", queue.Queue())
    monkeypatch.setattr(database_manager, "DATABASE_DIR", dirs["databases"])
    monkeypatch.setattr(raw_database_manager, "RAW_DATABASE_PATH", dirs["raw"] / "raw.db")
    for module in (processor, recovery):
        monkeypatch.setattr(module, "INVALID_DIR", dirs["invalid"])
        monkeypatch.setattr(module, "REPROCESSED_DIR", dirs["reprocessed"])
    monkeypatch.setattr(recovery, "FAILED_DIR", dirs["failed"])

    database_manager.initialize_database()
    raw_database_manager.initialize_raw_database()
    with subscriber.QUEUE_LOCK:
        subscriber.QUEUED_IDS.clear()
    saved_observers = list(subscriber.TELEMETRY_OBSERVERS)
    subscriber.TELEMETRY_OBSERVERS.clear()
    yield dirs
    subscriber.TELEMETRY_OBSERVERS[:] = saved_observers


def reading(ts=1_790_000_000, moisture=30.0, device="dev-1", **over):
    data = {"schema_version": 2, "device_id": device, "timestamp": ts,
            "sensors": {"soil_moisture_pct": moisture, "soil_temperature_c": 24.0, "soil_ec_us_cm": 1200.0, "soil_ph": 6.5,
                        "nitrogen_mg_kg": 20.0, "phosphorus_mg_kg": 10.0, "potassium_mg_kg": 15.0},
            "actuators": {"pump_state": False}}
    data.update(over)
    return data


def send(payload):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    subscriber.on_message(None, None, SimpleNamespace(payload=raw, topic=TOPIC))


def states():
    return {item["raw_record_id"]: item["state"] for item in lineage.list_lineage(limit=500)["items"]}


def only_lineage():
    items = lineage.list_lineage()["items"]
    assert len(items) == 1
    return items[0]


# ------------------------------------------------------------------ valid / duplicate / conflict
def test_valid_message_gets_explicit_state_row_link_and_events(pipeline):
    send(reading())
    item = only_lineage()
    assert item["state"] == "SAVED_TO_DATASET" and item["in_main_dataset"] is True
    assert item["device_id"] == "dev-1" and item["telemetry_timestamp"] == 1_790_000_000
    assert item["raw_record_id"] is not None and item["primary_row_id"] is not None

    stored = get_latest_telemetry(limit=1)[0]
    assert stored["id"] == item["primary_row_id"]

    types = [e["event_type"] for e in event_log.query_events(lineage_id=item["lineage_id"])["events"]]
    assert types == [ET.TELEMETRY_SAVED, ET.TELEMETRY_VALIDATING, ET.TELEMETRY_RECEIVED]
    saved = event_log.query_events(event_type=ET.TELEMETRY_SAVED)["events"][0]
    assert saved["raw_record_id"] == item["raw_record_id"]
    assert saved["telemetry_row_ref"] == f"{item['primary_database_file']}:{item['primary_row_id']}"


def test_dataset_membership_comes_from_state_not_from_absence_in_reprocessed(pipeline):
    send(reading())
    assert list(pipeline["reprocessed"].glob("*")) == []          # nothing in reprocessed/ ...
    assert only_lineage()["in_main_dataset"] is True               # ... yet the reading IS in the dataset


def test_duplicate_is_logged_but_stored_once(pipeline):
    send(reading()); send(reading())
    assert len(get_latest_telemetry(limit=10)) == 1
    assert sorted(states().values()) == ["DUPLICATE", "SAVED_TO_DATASET"]


def test_conflict_is_logged_and_audited(pipeline):
    send(reading(moisture=30.0)); send(reading(moisture=31.0))
    assert sorted(states().values()) == ["CONFLICT", "SAVED_TO_DATASET"]
    assert len(get_latest_telemetry(limit=10)) == 1
    assert event_log.count_events(ET.TELEMETRY_CONFLICT) == 1
    assert len(list(pipeline["reprocessed"].glob("*.jsonl"))) == 1


# ------------------------------------------------------------------ repair path
def test_malformed_message_is_queued_and_carries_lineage_ids(pipeline):
    send(b"{not json")
    item = only_lineage()
    assert item["state"] == "QUEUED_FOR_REPAIR" and item["in_main_dataset"] is False
    record = json.loads(next(pipeline["invalid"].glob("invalid_*.jsonl")).read_text().splitlines()[0])
    assert record["lineage_id"] == item["lineage_id"] and record["raw_record_id"] == item["raw_record_id"]


def legacy_payload():
    return {"deviceId": "dev-9", "timestamp": 1_790_000_500,
            "sensors": {"soil_moisture": 42.5, "soil_temperature": 25.5, "soil_ph_value": 6.8,
                        "nitrogen": 30.0, "phosphorus": 15.0, "potassium": 20.0},
            "actuators": {"pumpState": False}}


def run_repairs():
    for file_path, line, raw in list(processor.iter_pending_records()):
        processor.process_invalid_record(file_path, line, raw)


def test_repairable_message_ends_as_repair_saved_with_row_reference(pipeline):
    send(legacy_payload())
    assert only_lineage()["state"] == "QUEUED_FOR_REPAIR"
    run_repairs()
    item = only_lineage()
    assert item["state"] == "REPAIR_SAVED_TO_DATASET" and item["in_main_dataset"] is True
    assert item["device_id"] == "dev-9" and item["primary_row_id"] is not None
    assert get_latest_telemetry(limit=1)[0]["device_id"] == "dev-9"
    assert event_log.count_events(ET.TELEMETRY_REPAIRED) == 1


def test_irreparable_message_ends_invalid(pipeline):
    send(reading(moisture=150.0))
    run_repairs()
    item = only_lineage()
    assert item["state"] == "INVALID" and item["is_final"] and not item["in_main_dataset"]


# ------------------------------------------------------------------ operational failure + recovery
def test_storage_failure_goes_to_failed_then_recovers(pipeline, monkeypatch):
    original = subscriber.save_telemetry
    monkeypatch.setattr(subscriber, "save_telemetry", lambda t: (_ for _ in ()).throw(RuntimeError("db locked")))
    send(reading())
    item = only_lineage()
    assert item["state"] == "FAILED_RETRYING" and "db locked" in item["reason"]
    failed = json.loads(next(pipeline["failed"].glob("failed_*.jsonl")).read_text().splitlines()[0])
    assert failed["lineage_id"] == item["lineage_id"]

    monkeypatch.setattr(subscriber, "save_telemetry", original)
    summary = recovery.recover_failed_messages()
    assert summary["recovered"] == 1
    item = only_lineage()
    assert item["state"] == "SAVED_TO_DATASET" and item["primary_row_id"] is not None
    assert get_latest_telemetry(limit=1)[0]["device_id"] == "dev-1"


def test_exhausted_retries_need_attention(pipeline, monkeypatch):
    monkeypatch.setattr(subscriber, "save_telemetry", lambda t: (_ for _ in ()).throw(RuntimeError("down")))
    send(reading())
    monkeypatch.setattr(recovery, "save_telemetry", lambda t: (_ for _ in ()).throw(RuntimeError("still down")))
    recovery.recover_failed_messages(max_retries=1)
    item = only_lineage()
    assert item["state"] == "FAILED_NEEDS_ATTENTION" and item["is_final"]
    assert any(e["severity"] == "critical" for e in event_log.query_events(event_type=ET.TELEMETRY_NEEDS_ATTENTION)["events"])


def test_raw_archive_failure_is_surfaced_and_message_still_processed(pipeline, monkeypatch):
    monkeypatch.setattr(subscriber, "save_raw_message", lambda **k: (_ for _ in ()).throw(OSError("raw db down")))
    send(reading())
    assert event_log.count_events(ET.RAW_ARCHIVE_FAILED) == 1
    item = only_lineage()
    assert item["raw_record_id"] is None and item["state"] == "SAVED_TO_DATASET"
    assert event_log.query_events(event_type=ET.RAW_ARCHIVE_FAILED)["events"][0]["severity"] == "critical"


# ------------------------------------------------------------------ observers
def test_observer_runs_only_for_new_valid_readings(pipeline):
    seen = []
    subscriber.register_telemetry_observer(lambda data, ts: seen.append(data["timestamp"]))
    send(reading(ts=100 + 1_790_000_000)); send(reading(ts=100 + 1_790_000_000))   # second is a duplicate
    send(b"junk")
    assert seen == [1_790_000_100]


def test_failing_observer_cannot_break_ingestion(pipeline):
    subscriber.register_telemetry_observer(lambda d, t: (_ for _ in ()).throw(ValueError("boom")))
    send(reading())
    assert only_lineage()["state"] == "SAVED_TO_DATASET"


# ------------------------------------------------------------------ batch reconciliation
def test_controlled_batch_reconciles_every_input_with_a_final_state(pipeline):
    base = 1_790_001_000
    send(reading(ts=base + 1)); send(reading(ts=base + 2)); send(reading(ts=base + 3)); send(reading(ts=base + 4))
    send(reading(ts=base + 1))                         # duplicate
    send(reading(ts=base + 2, moisture=99.0))          # conflict
    send(b"{broken")                                   # malformed -> invalid after repair attempt
    send(reading(ts=base + 5, moisture=250.0))         # out of range
    send(legacy_payload())                             # repairable
    run_repairs()

    raw_ids = [row for row in states()]
    report = lineage.reconcile(expected_raw_ids=raw_ids)
    assert report["total"] == 9 and report["fully_reconciled"] is True
    by_state = report["by_state"]
    assert by_state["SAVED_TO_DATASET"] == 4 and by_state["DUPLICATE"] == 1 and by_state["CONFLICT"] == 1
    assert by_state["INVALID"] == 2 and by_state["REPAIR_SAVED_TO_DATASET"] == 1
    assert report["in_main_dataset"] == 5 and len(get_latest_telemetry(limit=50)) == 5
    # the raw archive agrees: every message was archived and none is stuck in "pending"
    import sqlite3
    statuses = []
    for path in raw_database_manager.get_raw_database_paths():
        conn = sqlite3.connect(str(path))
        statuses += [row[0] for row in conn.execute("SELECT processing_status FROM raw_telemetry")]
        conn.close()
    assert len(statuses) == 9 and "pending" not in statuses
