"""Unified System Event Log (append-only).

``storage/reprocessed/`` remains the specialised repair/recovery audit.
This module is the *complete* operational history: ingestion, pump
commands, alerts, AI recommendations, mode/profile/setting changes and
worker lifecycle.

Design rules
------------
* Append-only: SQLite triggers reject UPDATE and DELETE. A correction is
  a new event, never a rewrite.
* Outbox semantics: pass ``conn=`` to write an event in the *same*
  transaction as the state change it describes.
* Audit failures are never silent: when the database write fails the
  event is appended to a JSONL fallback file, a failure counter is
  incremented and ``audit_health()`` reports it (surfaced by /api/health).
  ``replay_fallback()`` re-inserts those events once the database works.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import events_fallback_dir
from database.app_database import get_app_connection
from services import event_types as ET

_STATE_LOCK = threading.Lock()
_AUDIT_STATE: dict[str, Any] = {
    "failures": 0,
    "last_error": None,
    "last_failure_at": None,
}
_FALLBACK_LOCK = threading.Lock()


def utc_iso(ts: float | None = None) -> str:
    moment = datetime.fromtimestamp(ts if ts is not None else time.time(), timezone.utc)
    return moment.isoformat()


def _clean(value: Any) -> Any:
    """Make a value strictly JSON-serialisable (no NaN/Infinity)."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_clean(v) for v in value]
    return value


def _dumps(details: Any) -> str | None:
    if details is None:
        return None
    return json.dumps(_clean(details), ensure_ascii=False, default=str, allow_nan=False)


_COLUMNS = (
    "event_id", "event_type", "category", "occurred_at", "occurred_ts", "severity",
    "source_component", "correlation_id", "device_id", "user_id", "status", "reason",
    "details_json", "raw_record_id", "lineage_id", "telemetry_row_ref", "command_id",
    "alert_id", "recommendation_id",
)

_INSERT_SQL = (
    f"INSERT INTO system_events ({', '.join(_COLUMNS)}) "
    f"VALUES ({', '.join('?' for _ in _COLUMNS)})"
)


def _build_record(
    event_type: str,
    *,
    severity: str,
    source_component: str,
    category: str | None,
    status: str | None,
    reason: str | None,
    details: Any,
    correlation_id: str | None,
    device_id: str | None,
    user_id: str | None,
    raw_record_id: int | None,
    lineage_id: str | None,
    telemetry_row_ref: str | None,
    command_id: str | None,
    alert_id: str | None,
    recommendation_id: str | None,
    now: float | None,
) -> dict[str, Any]:
    if severity not in ET.SEVERITY_RANK:
        raise ValueError(f"Unknown severity: {severity!r}")

    moment = now if now is not None else time.time()

    return {
        "event_id": uuid.uuid4().hex,
        "event_type": event_type,
        "category": category or ET.category_for(event_type),
        "occurred_at": utc_iso(moment),
        "occurred_ts": moment,
        "severity": severity,
        "source_component": source_component,
        "correlation_id": correlation_id,
        "device_id": device_id,
        "user_id": user_id,
        "status": status,
        "reason": (reason[:2000] if isinstance(reason, str) else reason),
        "details_json": _dumps(details),
        "raw_record_id": raw_record_id,
        "lineage_id": lineage_id,
        "telemetry_row_ref": telemetry_row_ref,
        "command_id": command_id,
        "alert_id": alert_id,
        "recommendation_id": recommendation_id,
    }


def _insert(conn: sqlite3.Connection, record: dict[str, Any]) -> None:
    conn.execute(_INSERT_SQL, tuple(record[column] for column in _COLUMNS))


def _note_failure(exc: BaseException) -> None:
    with _STATE_LOCK:
        _AUDIT_STATE["failures"] += 1
        _AUDIT_STATE["last_error"] = f"{type(exc).__name__}: {exc}"[:300]
        _AUDIT_STATE["last_failure_at"] = utc_iso()


def _write_fallback(record: dict[str, Any]) -> bool:
    try:
        directory = events_fallback_dir()
        directory.mkdir(parents=True, exist_ok=True)
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        path = directory / f"events_fallback_{day}.jsonl"
        line = json.dumps(record, ensure_ascii=False, default=str, allow_nan=False) + "\n"

        with _FALLBACK_LOCK:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())

        return True
    except Exception:  # noqa: BLE001 - last resort, must never raise
        return False


def record_event(
    event_type: str,
    *,
    severity: str = "info",
    source_component: str = "backend",
    category: str | None = None,
    status: str | None = None,
    reason: str | None = None,
    details: Any = None,
    correlation_id: str | None = None,
    device_id: str | None = None,
    user_id: str | None = None,
    raw_record_id: int | None = None,
    lineage_id: str | None = None,
    telemetry_row_ref: str | None = None,
    command_id: str | None = None,
    alert_id: str | None = None,
    recommendation_id: str | None = None,
    conn: sqlite3.Connection | None = None,
    now: float | None = None,
) -> str | None:
    """Append one event and return its ``event_id``.

    With ``conn`` the insert joins the caller's transaction (errors
    propagate so the caller's transaction rolls back consistently).
    Without ``conn`` the function never raises: on failure the event goes to
    the JSONL fallback file and the audit-failure counter is incremented.
    Returns ``None`` only if both the database and the fallback failed.
    """
    record = _build_record(
        event_type,
        severity=severity,
        source_component=source_component,
        category=category,
        status=status,
        reason=reason,
        details=details,
        correlation_id=correlation_id,
        device_id=device_id,
        user_id=user_id,
        raw_record_id=raw_record_id,
        lineage_id=lineage_id,
        telemetry_row_ref=telemetry_row_ref,
        command_id=command_id,
        alert_id=alert_id,
        recommendation_id=recommendation_id,
        now=now,
    )

    if conn is not None:
        _insert(conn, record)
        return record["event_id"]

    connection = None
    try:
        connection = get_app_connection()
        _insert(connection, record)
        return record["event_id"]
    except Exception as exc:  # noqa: BLE001
        _note_failure(exc)
        return record["event_id"] if _write_fallback(record) else None
    finally:
        if connection is not None:
            connection.close()


# --------------------------------------------------------------------------- #
# Queries
# --------------------------------------------------------------------------- #


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    raw_details = data.pop("details_json", None)
    try:
        data["details"] = json.loads(raw_details) if raw_details else None
    except (TypeError, ValueError):
        data["details"] = {"unparseable": raw_details}
    return data


def query_events(
    *,
    start_ts: float | None = None,
    end_ts: float | None = None,
    category: str | None = None,
    event_type: str | None = None,
    severity: str | None = None,
    min_severity: str | None = None,
    device_id: str | None = None,
    raw_record_id: int | None = None,
    lineage_id: str | None = None,
    command_id: str | None = None,
    alert_id: str | None = None,
    correlation_id: str | None = None,
    status: str | None = None,
    cursor: int | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Return ``{"events": [...], "next_cursor": int | None}`` newest first."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be an integer between 1 and 500.")

    conditions: list[str] = []
    params: list[Any] = []

    def add(clause: str, value: Any) -> None:
        conditions.append(clause)
        params.append(value)

    if start_ts is not None:
        add("occurred_ts >= ?", start_ts)
    if end_ts is not None:
        add("occurred_ts <= ?", end_ts)
    if category:
        add("category = ?", category)
    if event_type:
        add("event_type = ?", event_type)
    if severity:
        add("severity = ?", severity)
    if min_severity:
        if min_severity not in ET.SEVERITY_RANK:
            raise ValueError(f"Unknown severity: {min_severity!r}")
        allowed = [s for s in ET.SEVERITIES if ET.SEVERITY_RANK[s] >= ET.SEVERITY_RANK[min_severity]]
        conditions.append(f"severity IN ({', '.join('?' for _ in allowed)})")
        params.extend(allowed)
    if device_id:
        add("device_id = ?", device_id)
    if raw_record_id is not None:
        add("raw_record_id = ?", raw_record_id)
    if lineage_id:
        add("lineage_id = ?", lineage_id)
    if command_id:
        add("command_id = ?", command_id)
    if alert_id:
        add("alert_id = ?", alert_id)
    if correlation_id:
        add("correlation_id = ?", correlation_id)
    if status:
        add("status = ?", status)
    if cursor is not None:
        add("seq < ?", cursor)

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    connection = get_app_connection()
    try:
        rows = connection.execute(
            f"SELECT * FROM system_events {where} ORDER BY seq DESC LIMIT ?",
            (*params, limit + 1),
        ).fetchall()
    finally:
        connection.close()

    has_more = len(rows) > limit
    rows = rows[:limit]
    events = [_row_to_event(row) for row in rows]

    return {
        "events": events,
        "next_cursor": rows[-1]["seq"] if has_more and rows else None,
    }


def get_event(event_id: str) -> dict[str, Any] | None:
    connection = get_app_connection()
    try:
        row = connection.execute(
            "SELECT * FROM system_events WHERE event_id = ?", (event_id,)
        ).fetchone()
    finally:
        connection.close()
    return _row_to_event(row) if row else None


def count_events(event_type: str | None = None) -> int:
    connection = get_app_connection()
    try:
        if event_type:
            return connection.execute(
                "SELECT COUNT(*) FROM system_events WHERE event_type = ?", (event_type,)
            ).fetchone()[0]
        return connection.execute("SELECT COUNT(*) FROM system_events").fetchone()[0]
    finally:
        connection.close()


# --------------------------------------------------------------------------- #
# Audit health and fallback replay
# --------------------------------------------------------------------------- #


def _fallback_files() -> list[Path]:
    directory = events_fallback_dir()
    if not directory.exists():
        return []
    return sorted(directory.glob("events_fallback_*.jsonl"))


def pending_fallback_count() -> int:
    total = 0
    for path in _fallback_files():
        try:
            with path.open("r", encoding="utf-8") as handle:
                total += sum(1 for line in handle if line.strip())
        except OSError:
            continue
    return total


def audit_health() -> dict[str, Any]:
    """Describe the health of the audit trail itself."""
    with _STATE_LOCK:
        state = dict(_AUDIT_STATE)
    pending = pending_fallback_count()
    state["pending_fallback_events"] = pending
    state["ok"] = pending == 0
    return state


def reset_audit_state() -> None:
    """For tests."""
    with _STATE_LOCK:
        _AUDIT_STATE.update({"failures": 0, "last_error": None, "last_failure_at": None})


def replay_fallback() -> dict[str, int]:
    """Insert events from fallback files into the database.

    A fallback file is renamed to ``*.replayed`` only after every record in
    it was inserted (or was already present), so a crash never loses audit
    data. Returns counts.
    """
    inserted = skipped = failed = 0

    for path in _fallback_files():
        try:
            with path.open("r", encoding="utf-8") as handle:
                lines = [line for line in handle if line.strip()]
        except OSError:
            failed += 1
            continue

        file_ok = True
        connection = None

        try:
            connection = get_app_connection()
            for line in lines:
                try:
                    record = json.loads(line)
                    values = tuple(record.get(column) for column in _COLUMNS)
                    connection.execute(_INSERT_SQL, values)
                    inserted += 1
                except sqlite3.IntegrityError:
                    skipped += 1  # already replayed
                except (ValueError, TypeError):
                    failed += 1
                    file_ok = False
        except sqlite3.Error:
            failed += 1
            file_ok = False
        finally:
            if connection is not None:
                connection.close()

        if file_ok:
            try:
                path.rename(path.with_suffix(".jsonl.replayed"))
            except OSError:
                failed += 1

    if inserted:
        record_event(
            ET.AUDIT_REPLAYED,
            source_component="event_log",
            details={"inserted": inserted, "skipped": skipped, "failed": failed},
        )

    return {"inserted": inserted, "skipped": skipped, "failed": failed}
