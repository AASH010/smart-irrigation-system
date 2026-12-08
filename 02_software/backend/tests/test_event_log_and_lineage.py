"""Unified event log, data lineage and heartbeats."""

import sqlite3

import pytest

from database.app_database import get_app_connection
from services import event_log, heartbeat, lineage
from services import event_types as ET


def test_record_event_and_query_filters():
    first = event_log.record_event(
        ET.MODE_CHANGED, source_component="t", details={"old": "AUTO", "new": "MANUAL"}
    )
    event_log.record_event(ET.PUMP_COMMAND_REJECTED, severity="warning", device_id="d1")
    event_log.record_event(ET.PUMP_SAFETY_STOP, severity="critical", device_id="d1")

    everything = event_log.query_events()["events"]
    assert len(everything) == 3
    assert everything[-1]["event_id"] == first
    assert everything[-1]["details"] == {"old": "AUTO", "new": "MANUAL"}
    assert everything[-1]["category"] == "mode"

    assert len(event_log.query_events(category="pump")["events"]) == 2
    assert len(event_log.query_events(severity="critical")["events"]) == 1
    assert len(event_log.query_events(min_severity="warning")["events"]) == 2
    assert len(event_log.query_events(device_id="d1")["events"]) == 2
    assert event_log.query_events(device_id="nobody")["events"] == []


def test_query_pagination_cursor():
    for index in range(7):
        event_log.record_event(ET.API_ERROR, reason=f"e{index}")

    page1 = event_log.query_events(limit=3)
    assert [e["reason"] for e in page1["events"]] == ["e6", "e5", "e4"]
    assert page1["next_cursor"] is not None

    page2 = event_log.query_events(limit=3, cursor=page1["next_cursor"])
    assert [e["reason"] for e in page2["events"]] == ["e3", "e2", "e1"]

    page3 = event_log.query_events(limit=3, cursor=page2["next_cursor"])
    assert [e["reason"] for e in page3["events"]] == ["e0"]
    assert page3["next_cursor"] is None


def test_query_rejects_bad_limit_and_severity():
    with pytest.raises(ValueError):
        event_log.query_events(limit=0)
    with pytest.raises(ValueError):
        event_log.query_events(min_severity="loud")


def test_event_log_is_append_only():
    event_id = event_log.record_event(ET.API_ERROR, reason="original")
    connection = get_app_connection()
    try:
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute("UPDATE system_events SET reason='x' WHERE event_id=?", (event_id,))
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute("DELETE FROM system_events WHERE event_id=?", (event_id,))
    finally:
        connection.close()
    assert event_log.get_event(event_id)["reason"] == "original"


def test_nan_details_are_serialised_safely():
    event_id = event_log.record_event(ET.API_ERROR, details={"v": float("nan"), "w": [1.0, float("inf")]})
    assert event_log.get_event(event_id)["details"] == {"v": None, "w": [1.0, None]}


def test_audit_failure_goes_to_fallback_and_is_visible_then_replayable(monkeypatch):
    def broken():
        raise sqlite3.OperationalError("disk I/O error")

    original = event_log.get_app_connection
    monkeypatch.setattr(event_log, "get_app_connection", broken)
    event_id = event_log.record_event(ET.PUMP_SAFETY_STOP, severity="critical", reason="x")
    assert event_id is not None  # persisted to the fallback file

    health = event_log.audit_health()
    assert health["failures"] == 1
    assert health["pending_fallback_events"] == 1
    assert health["ok"] is False

    monkeypatch.setattr(event_log, "get_app_connection", original)
    result = event_log.replay_fallback()
    assert result["inserted"] == 1
    assert event_log.get_event(event_id)["reason"] == "x"
    assert event_log.audit_health()["pending_fallback_events"] == 0
    assert event_log.count_events(ET.AUDIT_REPLAYED) == 1


def test_event_joins_callers_transaction_and_rolls_back_with_it():
    from database.app_database import transaction

    with pytest.raises(RuntimeError):
        with transaction() as conn:
            event_log.record_event(ET.API_ERROR, reason="in-tx", conn=conn)
            raise RuntimeError("abort")
    assert event_log.count_events() == 0


def test_lineage_flow_saved_and_dataset_flag():
    lid = lineage.begin(41, "t/topic")
    assert lineage.get_lineage(lid)["state"] == ET.RECEIVED
    assert lineage.get_lineage(lid)["in_main_dataset"] is False

    assert lineage.transition(
        lid, ET.SAVED_TO_DATASET, device_id="d1", telemetry_timestamp=100,
        primary_row_id=7, primary_database_file="telemetry_x.db",
    )
    row = lineage.get_lineage(lid)
    assert row["state"] == ET.SAVED_TO_DATASET
    assert row["in_main_dataset"] is True and row["is_final"] is True

    events = event_log.query_events(lineage_id=lid)["events"]
    assert [e["event_type"] for e in events] == [ET.TELEMETRY_SAVED, ET.TELEMETRY_RECEIVED]
    assert events[0]["telemetry_row_ref"] == "telemetry_x.db:7"
    assert events[0]["raw_record_id"] is None  # supplied only when the caller passes it


def test_repair_path_states_are_pending_until_terminal():
    lid = lineage.begin(1, "t")
    lineage.transition(lid, ET.QUEUED_FOR_REPAIR, reason="alias")
    assert lineage.get_lineage(lid)["is_final"] is False
    assert lineage.summary()["pending"] == 1

    lineage.transition(lid, ET.REPAIR_SAVED_TO_DATASET, device_id="d", primary_row_id=1,
                       primary_database_file="f.db", component="invalid_processor")
    assert lineage.get_lineage(lid)["in_main_dataset"] is True
    assert lineage.summary()["pending"] == 0


def test_transition_without_lineage_id_still_logs_event():
    assert lineage.transition(None, ET.INVALID, reason="orphan") is False
    assert event_log.count_events(ET.TELEMETRY_INVALID) == 1


def test_unknown_state_rejected():
    with pytest.raises(ValueError):
        lineage.transition("x", "NOT_A_STATE")


def test_list_and_reconcile_batch():
    ids = []
    for raw_id in range(1, 6):
        lid = lineage.begin(raw_id, "t")
        ids.append(lid)
    lineage.transition(ids[0], ET.SAVED_TO_DATASET)
    lineage.transition(ids[1], ET.DUPLICATE)
    lineage.transition(ids[2], ET.INVALID)
    lineage.transition(ids[3], ET.FAILED_RETRYING)

    report = lineage.reconcile(expected_raw_ids=[1, 2, 3, 4, 5, 6])
    assert report["total"] == 5
    assert report["missing_raw_ids"] == [6]
    assert {item["raw_record_id"] for item in report["pending_items"]} == {4, 5}
    assert report["fully_reconciled"] is False

    lineage.transition(ids[3], ET.FAILED_NEEDS_ATTENTION)
    lineage.transition(ids[4], ET.CONFLICT)
    final = lineage.reconcile(expected_raw_ids=[1, 2, 3, 4, 5])
    assert final["fully_reconciled"] is True

    only_dups = lineage.list_lineage(state=ET.DUPLICATE)["items"]
    assert len(only_dups) == 1 and only_dups[0]["raw_record_id"] == 2
    page = lineage.list_lineage(limit=2)
    assert len(page["items"]) == 2 and page["next_cursor"]
    nxt = lineage.list_lineage(limit=2, cursor=page["next_cursor"])
    assert len(nxt["items"]) == 2


def test_lineage_never_raises_when_db_broken(monkeypatch):
    monkeypatch.setattr("services.lineage.transaction", lambda: (_ for _ in ()).throw(sqlite3.OperationalError("boom")))
    assert lineage.begin(1, "t") is None
    assert event_log.audit_health()["failures"] >= 1


def test_heartbeats_roundtrip():
    assert heartbeat.get_heartbeat("subscriber") is None
    assert heartbeat.beat("subscriber", "up", {"messages": 3}, now=100.0)
    beat = heartbeat.get_heartbeat("subscriber")
    assert beat["status"] == "up" and beat["beat_ts"] == 100.0 and beat["details"] == {"messages": 3}
    heartbeat.beat("subscriber", "degraded", now=200.0)
    assert heartbeat.all_heartbeats()["subscriber"]["beat_ts"] == 200.0
