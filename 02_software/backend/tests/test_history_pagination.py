"""Telemetry history: filtering and paging happen in SQL, across rotated databases."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import database.database_manager as database_manager
import repositories.telemetry_repository as repository
from api.main import create_app
from models.telemetry import Telemetry

BASE = 1_790_000_000


def reading(ts, device="dev-1", moisture=40.0):
    return Telemetry.model_validate({
        "schema_version": 2, "device_id": device, "timestamp": ts,
        "sensors": {"soil_moisture_pct": moisture, "soil_temperature_c": 24.0, "soil_ec_us_cm": 1200.0, "soil_ph": 6.5,
                    "nitrogen_mg_kg": None, "phosphorus_mg_kg": None, "potassium_mg_kg": None},
        "actuators": {"pump_state": False}})


@pytest.fixture
def dbdir(tmp_path, monkeypatch):
    directory = tmp_path / "databases"
    directory.mkdir()
    monkeypatch.setattr(database_manager, "DATABASE_DIR", directory)
    return directory


@pytest.fixture
def many(dbdir):
    """250 readings, one per minute, oldest first."""
    for i in range(250):
        repository.save_telemetry(reading(BASE + i * 60))
    return BASE


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def test_latest_is_ordered_and_limited_in_sql(many):
    rows = repository.get_latest_telemetry(limit=5)
    assert [r["timestamp"] for r in rows] == [BASE + (249 - i) * 60 for i in range(5)]


def test_offset_pages_do_not_overlap_or_skip(many):
    first = repository.get_latest_telemetry(limit=10)
    second = repository.get_latest_telemetry(limit=10, offset=10)
    third = repository.get_latest_telemetry(limit=10, offset=20)
    stamps = [r["timestamp"] for r in first + second + third]
    assert stamps == sorted(stamps, reverse=True) and len(set(stamps)) == 30
    assert repository.get_latest_telemetry(limit=10, offset=245)[-1]["timestamp"] == BASE


def test_invalid_offset_is_rejected(many):
    for bad in (-1, True, "3"):
        with pytest.raises(ValueError):
            repository.get_latest_telemetry(limit=1, offset=bad)


def test_old_date_range_beyond_the_newest_100_rows_is_found(many):
    start, end = BASE + 10 * 60, BASE + 19 * 60                 # far older than the newest 100 rows
    rows = repository.get_latest_telemetry(limit=100, start_timestamp=start, end_timestamp=end)
    assert [r["timestamp"] for r in rows] == [BASE + (19 - i) * 60 for i in range(10)]


def test_api_history_returns_old_ranges_and_pages(many):
    client = TestClient(create_app())
    old = client.get("/api/telemetry/history",
                     params={"start_time": iso(BASE + 5 * 60), "end_time": iso(BASE + 14 * 60), "limit": 100}).json()
    assert old["count"] == 10                                      # previously: 0 (outside the newest-100 window)
    assert {r["timestamp"] for r in old["data"]} == {BASE + i * 60 for i in range(5, 15)}

    page1 = client.get("/api/telemetry/history", params={"limit": 20}).json()
    page2 = client.get("/api/telemetry/history", params={"limit": 20, "offset": page1["next_offset"]}).json()
    assert page1["offset"] == 0 and page1["next_offset"] == 20 and page2["offset"] == 20
    assert page1["data"][-1]["timestamp"] > page2["data"][0]["timestamp"]
    last = client.get("/api/telemetry/history", params={"limit": 100, "offset": 200}).json()
    assert last["count"] == 50 and last["next_offset"] is None


def test_device_filter_with_time_range(dbdir):
    for i in range(30):
        repository.save_telemetry(reading(BASE + i, device="a"))
        repository.save_telemetry(reading(BASE + i, device="b"))
    rows = repository.get_telemetry_by_device("b", limit=100, start_timestamp=BASE + 10, end_timestamp=BASE + 12)
    assert [(r["device_id"], r["timestamp"]) for r in rows] == [("b", BASE + 12), ("b", BASE + 11), ("b", BASE + 10)]


def test_reads_merge_across_rotated_databases(dbdir, monkeypatch):
    for i in range(5):
        repository.save_telemetry(reading(BASE + i))
    monkeypatch.setattr(database_manager, "MAX_DATABASE_SIZE_BYTES", 1)      # force rotation
    for i in range(5, 10):
        repository.save_telemetry(reading(BASE + i))
    monkeypatch.setattr(database_manager, "MAX_DATABASE_SIZE_BYTES", 10**9)
    assert len(database_manager.get_database_paths()) >= 2
    rows = repository.get_latest_telemetry(limit=100)
    assert [r["timestamp"] for r in rows] == [BASE + i for i in range(9, -1, -1)]
    page = repository.get_latest_telemetry(limit=4, offset=3)
    assert [r["timestamp"] for r in page] == [BASE + i for i in (6, 5, 4, 3)]
    window = repository.get_latest_telemetry(limit=100, start_timestamp=BASE + 3, end_timestamp=BASE + 6)
    assert [r["timestamp"] for r in window] == [BASE + i for i in (6, 5, 4, 3)]


def test_find_telemetry_row_links_to_database_file(dbdir):
    repository.save_telemetry(reading(BASE))
    row = repository.find_telemetry_row("dev-1", BASE)
    assert row["id"] == 1 and row["database_file"].endswith(".db") and row["device_id"] == "dev-1"
    assert repository.find_telemetry_row("dev-1", BASE + 1) is None
    assert repository.find_telemetry_row("other", BASE) is None
