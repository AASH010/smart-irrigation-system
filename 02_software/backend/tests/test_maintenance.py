"""Backup, export and audited pruning of the append-only event log."""

import json
import sqlite3

import pytest

from database.app_database import get_app_connection
from services import event_log, maintenance, settings_service
from services import event_types as ET


def add_events(count, ts):
    for i in range(count):
        event_log.record_event(ET.API_ERROR, reason=f"e{i}", now=ts + i)


def test_backup_is_a_consistent_copy(tmp_path):
    settings_service.persist_mode("MANUAL", actor="me")
    add_events(3, 1_000.0)
    backup = maintenance.backup_app_database(tmp_path / "bk")
    copy = sqlite3.connect(str(backup))
    try:
        assert copy.execute("SELECT COUNT(*) FROM system_events").fetchone()[0] >= 4
        assert copy.execute("SELECT value_json FROM system_settings WHERE key='mode'").fetchone()[0] == '"MANUAL"'
    finally:
        copy.close()


def test_export_writes_every_event_as_json_lines(tmp_path):
    add_events(5, 1_000.0)
    result = maintenance.export_events(tmp_path / "ex")
    lines = open(result["file"], encoding="utf-8").read().splitlines()
    assert result["count"] == 5 == len(lines)
    assert [json.loads(l)["reason"] for l in lines] == [f"e{i}" for i in range(5)]


def test_prune_exports_first_then_deletes_only_old_events_and_is_audited(tmp_path):
    add_events(4, 1_000.0)                       # ancient
    event_log.record_event(ET.API_ERROR, reason="recent")
    result = maintenance.prune_events(30, tmp_path / "ex")
    assert result["deleted"] == 4 and result["exported"]
    remaining = [e["reason"] for e in event_log.query_events()["events"]]
    assert "recent" in remaining and not any(r and r.startswith("e") and r != "recent" for r in remaining[1:])
    assert event_log.count_events(ET.AUDIT_PRUNED) == 1
    assert len(open(result["exported"]).read().splitlines()) == 4


def test_append_only_protection_is_restored_after_pruning(tmp_path):
    add_events(2, 1_000.0)
    maintenance.prune_events(30, tmp_path / "ex")
    event_id = event_log.record_event(ET.API_ERROR, reason="x")
    conn = get_app_connection()
    try:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM system_events WHERE event_id = ?", (event_id,))
    finally:
        conn.close()


def test_dry_run_and_nothing_to_prune_delete_nothing(tmp_path):
    add_events(3, 1_000.0)
    assert maintenance.prune_events(30, tmp_path / "ex", dry_run=True) == {
        "deleted": 0, "would_delete": 3, "exported": None, "dry_run": True}
    assert event_log.count_events() == 3
    assert maintenance.prune_events(100_000, tmp_path / "ex")["deleted"] == 0
    with pytest.raises(ValueError):
        maintenance.prune_events(0, tmp_path / "ex")
