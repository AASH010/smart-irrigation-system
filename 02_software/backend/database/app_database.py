"""Application database for AeroSoil control-plane state.

One SQLite file holds everything that is not raw/primary telemetry:
settings, plant profiles, pump commands and state, alerts, AI
recommendations, the append-only unified event log and data-lineage
records. Using one database lets related changes (for example a state
change and its audit event) commit in a single transaction, which is the
outbox pattern recommended in the implementation plan.

Timestamps used for logic are stored as epoch seconds (REAL). Timestamps
meant for people are ISO-8601 UTC strings.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from config import app_database_path

SCHEMA_VERSION = 1

# Columns added after the first release: (name, DDL). Existing rows keep NULL / the default.
_ADDED_COLUMNS = {
    "pump_commands": [
        ("publish_duration_ms", "REAL"),
        ("publish_attempts", "INTEGER NOT NULL DEFAULT 1"),
        ("last_publish_ts", "REAL"),
        ("ack_count", "INTEGER NOT NULL DEFAULT 0"),
        ("device_operating_mode", "TEXT"),
        ("device_processing_ms", "REAL"),
    ],
    "pump_runtime": [("device_operating_mode", "TEXT")],
}

_INIT_LOCK = threading.RLock()
_INITIALISED: set[str] = set()

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_info (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Append-only unified system event log -------------------------------------
CREATE TABLE IF NOT EXISTS system_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL,
    category TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    occurred_ts REAL NOT NULL,
    severity TEXT NOT NULL,
    source_component TEXT NOT NULL,
    correlation_id TEXT,
    device_id TEXT,
    user_id TEXT,
    status TEXT,
    reason TEXT,
    details_json TEXT,
    raw_record_id INTEGER,
    lineage_id TEXT,
    telemetry_row_ref TEXT,
    command_id TEXT,
    alert_id TEXT,
    recommendation_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON system_events(occurred_ts);
CREATE INDEX IF NOT EXISTS idx_events_type ON system_events(event_type);
CREATE INDEX IF NOT EXISTS idx_events_category ON system_events(category);
CREATE INDEX IF NOT EXISTS idx_events_device ON system_events(device_id);
CREATE INDEX IF NOT EXISTS idx_events_raw ON system_events(raw_record_id);
CREATE INDEX IF NOT EXISTS idx_events_command ON system_events(command_id);
CREATE TRIGGER IF NOT EXISTS trg_events_no_update
BEFORE UPDATE ON system_events
BEGIN SELECT RAISE(ABORT, 'system_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_events_no_delete
BEFORE DELETE ON system_events
BEGIN SELECT RAISE(ABORT, 'system_events is append-only'); END;

-- Explicit data lineage: one row per incoming MQTT telemetry message --------
CREATE TABLE IF NOT EXISTS telemetry_lineage (
    lineage_id TEXT PRIMARY KEY,
    raw_record_id INTEGER,
    topic TEXT,
    received_at TEXT NOT NULL,
    state TEXT NOT NULL,
    reason TEXT,
    device_id TEXT,
    telemetry_timestamp INTEGER,
    primary_row_id INTEGER,
    primary_database_file TEXT,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_lineage_raw
    ON telemetry_lineage(raw_record_id) WHERE raw_record_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_lineage_state ON telemetry_lineage(state);
CREATE INDEX IF NOT EXISTS idx_lineage_device ON telemetry_lineage(device_id);

-- Settings and plant profile ---------------------------------------------------
CREATE TABLE IF NOT EXISTS system_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT
);

CREATE TABLE IF NOT EXISTS plant_profiles (
    profile_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    name TEXT NOT NULL,
    plant_type TEXT,
    growth_stage TEXT,
    soil_type TEXT,
    growing_context TEXT,
    moisture_start_pct REAL NOT NULL,
    moisture_stop_pct REAL NOT NULL,
    sensor_freshness_s INTEGER NOT NULL,
    max_runtime_s INTEGER NOT NULL,
    min_off_s INTEGER NOT NULL,
    manual_assist_start_grace_s INTEGER NOT NULL,
    manual_assist_stop_grace_s INTEGER NOT NULL,
    daily_cap_s INTEGER,
    source TEXT NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL,
    created_by TEXT,
    PRIMARY KEY (profile_id, version)
);

-- Latest known state per device (control-plane view of telemetry) ------------
CREATE TABLE IF NOT EXISTS device_state (
    device_id TEXT PRIMARY KEY,
    last_timestamp INTEGER NOT NULL,
    last_received_ts REAL NOT NULL,
    moisture REAL,
    temperature REAL,
    ph REAL,
    ec REAL,
    nitrogen REAL,
    phosphorus REAL,
    potassium REAL,
    pump_state INTEGER NOT NULL
);

-- Pump control -----------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pump_commands (
    command_id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    device_id TEXT NOT NULL,
    desired_state INTEGER NOT NULL,
    source TEXT NOT NULL,
    reason TEXT,
    requested_by TEXT,
    mode_at_request TEXT,
    status TEXT NOT NULL,
    failure_reason TEXT,
    created_ts REAL NOT NULL,
    expires_ts REAL NOT NULL,
    published_ts REAL,
    acknowledged_ts REAL,
    confirmed_ts REAL,
    ack_result TEXT,
    reported_state INTEGER,
    profile_id TEXT,
    profile_version INTEGER,
    correlation_id TEXT,
    recommendation_id TEXT,
    alert_id TEXT,
    updated_ts REAL NOT NULL,
    publish_duration_ms REAL,
    publish_attempts INTEGER NOT NULL DEFAULT 1,
    last_publish_ts REAL,
    ack_count INTEGER NOT NULL DEFAULT 0,
    device_operating_mode TEXT,
    device_processing_ms REAL
);
CREATE INDEX IF NOT EXISTS idx_commands_device ON pump_commands(device_id, created_ts);
CREATE INDEX IF NOT EXISTS idx_commands_status ON pump_commands(status);

CREATE TABLE IF NOT EXISTS pump_runtime (
    device_id TEXT PRIMARY KEY,
    commanded_state INTEGER NOT NULL DEFAULT 0,
    commanded_ts REAL,
    reported_state INTEGER,
    reported_ts REAL,
    confirmation TEXT NOT NULL DEFAULT 'unknown',
    last_command_id TEXT,
    last_off_ts REAL,
    cycle_seq INTEGER NOT NULL DEFAULT 1,
    safety_override_active INTEGER NOT NULL DEFAULT 0,
    safety_override_reason TEXT,
    off_retry_count INTEGER NOT NULL DEFAULT 0,
    last_safety_ts REAL,
    updated_ts REAL NOT NULL,
    device_operating_mode TEXT
);

CREATE TABLE IF NOT EXISTS pump_sessions (
    session_id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    started_ts REAL NOT NULL,
    ended_ts REAL,
    start_source TEXT,
    end_source TEXT,
    end_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_device ON pump_sessions(device_id, started_ts);

CREATE TABLE IF NOT EXISTS pump_state_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    occurred_ts REAL NOT NULL,
    commanded_state INTEGER,
    reported_state INTEGER,
    confirmation TEXT,
    source TEXT,
    command_id TEXT,
    note TEXT
);

-- Alerts -------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS alerts (
    alert_id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    category TEXT NOT NULL,
    severity TEXT NOT NULL,
    device_id TEXT NOT NULL,
    profile_id TEXT,
    profile_version INTEGER,
    cycle_key TEXT NOT NULL,
    escalation_level INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    message TEXT,
    created_ts REAL NOT NULL,
    deadline_ts REAL,
    acknowledged_ts REAL,
    resolved_ts REAL,
    moisture_pct REAL,
    threshold_pct REAL,
    recommended_action TEXT,
    recommendation_id TEXT,
    resolution TEXT,
    resolution_json TEXT,
    command_id TEXT,
    updated_ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts(status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_alerts_dedupe
    ON alerts(device_id, type, cycle_key, escalation_level);

-- AI recommendations ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ai_recommendations (
    recommendation_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    created_ts REAL NOT NULL,
    telemetry_timestamp INTEGER,
    model_name TEXT,
    model_version TEXT,
    model_hash TEXT,
    predicted_class TEXT,
    confidence REAL,
    ai_status TEXT NOT NULL,
    trace_json TEXT,
    decision_status TEXT NOT NULL,
    decision_reason TEXT,
    mode TEXT,
    profile_id TEXT,
    profile_version INTEGER,
    command_id TEXT,
    user_response TEXT,
    user_response_ts REAL,
    updated_ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_device ON ai_recommendations(device_id, created_ts);

-- Process coordination and health ---------------------------------------------------
CREATE TABLE IF NOT EXISTS runtime_lease (
    name TEXT PRIMARY KEY,
    instance_id TEXT NOT NULL,
    pid INTEGER,
    heartbeat_ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS component_heartbeats (
    component TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    beat_ts REAL NOT NULL,
    details_json TEXT
);
"""


def get_db_path() -> Path:
    return app_database_path()


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=15, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 15000")
    try:
        connection.execute("PRAGMA journal_mode = WAL")
    except sqlite3.DatabaseError:
        pass
    return connection


def init_app_database(path: Path | None = None) -> Path:
    """Create the schema if needed. Safe to call repeatedly."""
    target = Path(path) if path else get_db_path()

    with _INIT_LOCK:
        connection = _connect(target)
        try:
            connection.executescript(SCHEMA)
            # Application databases created before schema v2 lack device_state.ec.
            columns = {row[1] for row in connection.execute("PRAGMA table_info(device_state)")}
            if "ec" not in columns:
                connection.execute("ALTER TABLE device_state ADD COLUMN ec REAL")
            # Databases created before the command-confirmation work lack these nullable columns.
            for table, additions in _ADDED_COLUMNS.items():
                existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
                for name, ddl in additions:
                    if name not in existing:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
            connection.execute(
                "INSERT OR IGNORE INTO schema_info(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
        finally:
            connection.close()
        _INITIALISED.add(str(target))

    return target


def get_app_connection() -> sqlite3.Connection:
    """Open a connection to the application database (autocommit mode).

    Use :func:`transaction` for multi-statement atomic changes.
    """
    target = get_db_path()

    if str(target) not in _INITIALISED or not target.exists():
        init_app_database(target)

    return _connect(target)


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    """``BEGIN IMMEDIATE`` transaction: commit on success, rollback on error.

    IMMEDIATE takes the write lock up front, so concurrent writers (for
    example the API and the control watchdog) serialise instead of failing
    half-way through.
    """
    connection = get_app_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        else:
            connection.execute("COMMIT")
    finally:
        connection.close()


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    conn = get_app_connection()
    try:
        yield conn
    finally:
        conn.close()


def reset_initialisation_cache() -> None:
    """For tests that switch the database path."""
    with _INIT_LOCK:
        _INITIALISED.clear()
