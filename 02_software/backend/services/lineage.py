"""Explicit data lineage for every incoming MQTT telemetry message.

The frontend must decide whether a reading is in the main dataset from the
``state`` stored here, never from the absence of a record in
``storage/reprocessed/``. A reading is in the dataset only for the states
``SAVED_TO_DATASET`` and ``REPAIR_SAVED_TO_DATASET``.

Every state change writes the lineage row and its audit event in ONE
transaction. All public functions are safe to call from the ingestion
path: they never raise (failures are counted by the event log).
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from typing import Any

from database.app_database import get_app_connection, transaction
from services import event_log
from services import event_types as ET

COMPONENT = "lineage"


def _iso(ts: float | None = None) -> str:
    return event_log.utc_iso(ts)


def _safe(callable_, *args, **kwargs):
    try:
        return callable_(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - lineage must never break ingestion
        event_log._note_failure(exc)
        return None


def begin(
    raw_record_id: int | None,
    topic: str | None,
    *,
    now: float | None = None,
) -> str | None:
    """Register a newly received message (state RECEIVED). Returns lineage_id."""
    lineage_id = uuid.uuid4().hex
    received = _iso(now)

    def _do() -> str:
        with transaction() as conn:
            conn.execute(
                """
                INSERT INTO telemetry_lineage
                    (lineage_id, raw_record_id, topic, received_at, state, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (lineage_id, raw_record_id, topic, received, ET.RECEIVED, received),
            )
            event_log.record_event(
                ET.TELEMETRY_RECEIVED,
                source_component="subscriber",
                status=ET.RECEIVED,
                raw_record_id=raw_record_id,
                lineage_id=lineage_id,
                details={"topic": topic},
                conn=conn,
                now=now,
            )
        return lineage_id

    return _safe(_do)


def archive_failed(topic: str | None, error: str) -> None:
    """Raw archive failed: no raw id exists, so record it explicitly."""
    event_log.record_event(
        ET.RAW_ARCHIVE_FAILED,
        severity="critical",
        source_component="subscriber",
        reason=error,
        details={"topic": topic},
    )


def transition(
    lineage_id: str | None,
    state: str,
    *,
    reason: str | None = None,
    device_id: str | None = None,
    telemetry_timestamp: int | None = None,
    primary_row_id: int | None = None,
    primary_database_file: str | None = None,
    raw_record_id: int | None = None,
    component: str = "subscriber",
    details: dict[str, Any] | None = None,
    now: float | None = None,
) -> bool:
    """Move a message to ``state`` and log the matching event atomically.

    When ``lineage_id`` is ``None`` (message archived before lineage existed
    or the lineage insert failed) only the event is written.
    """
    if state not in ET.LINEAGE_STATES:
        raise ValueError(f"Unknown lineage state: {state!r}")

    event_type, severity = ET.LINEAGE_EVENT[state]
    row_ref = (
        f"{primary_database_file}:{primary_row_id}"
        if primary_row_id is not None and primary_database_file
        else None
    )

    def _do() -> bool:
        with transaction() as conn:
            if lineage_id:
                cursor = conn.execute(
                    """
                    UPDATE telemetry_lineage
                       SET state = ?,
                           reason = COALESCE(?, reason),
                           device_id = COALESCE(?, device_id),
                           telemetry_timestamp = COALESCE(?, telemetry_timestamp),
                           primary_row_id = COALESCE(?, primary_row_id),
                           primary_database_file = COALESCE(?, primary_database_file),
                           updated_at = ?
                     WHERE lineage_id = ?
                    """,
                    (
                        state,
                        reason,
                        device_id,
                        telemetry_timestamp,
                        primary_row_id,
                        primary_database_file,
                        _iso(now),
                        lineage_id,
                    ),
                )
                found = cursor.rowcount == 1
            else:
                found = False

            event_log.record_event(
                event_type,
                severity=severity,
                source_component=component,
                status=state,
                reason=reason,
                device_id=device_id,
                raw_record_id=raw_record_id,
                lineage_id=lineage_id,
                telemetry_row_ref=row_ref,
                details={
                    **(details or {}),
                    **({"telemetry_timestamp": telemetry_timestamp} if telemetry_timestamp else {}),
                    **({} if found or not lineage_id else {"lineage_row_missing": True}),
                },
                conn=conn,
                now=now,
            )
            return found

    result = _safe(_do)
    return bool(result)


def lookup_primary_ref(device_id: str | None, timestamp: int | None) -> tuple[int | None, str | None]:
    """Find (row id, database file) of a stored reading, or (None, None)."""
    if not device_id or not timestamp:
        return None, None
    try:
        from repositories.telemetry_repository import find_telemetry_row

        row = find_telemetry_row(device_id, timestamp)
    except Exception:  # noqa: BLE001
        return None, None
    if not row:
        return None, None
    return row.get("id"), row.get("database_file")


def get_lineage(lineage_id: str) -> dict[str, Any] | None:
    connection = get_app_connection()
    try:
        row = connection.execute(
            "SELECT * FROM telemetry_lineage WHERE lineage_id = ?", (lineage_id,)
        ).fetchone()
    finally:
        connection.close()
    return _with_flags(dict(row)) if row else None


def _with_flags(data: dict[str, Any]) -> dict[str, Any]:
    data["in_main_dataset"] = data["state"] in ET.IN_DATASET_STATES
    data["is_final"] = data["state"] in ET.FINAL_STATES
    return data


def list_lineage(
    *,
    state: str | None = None,
    device_id: str | None = None,
    raw_record_id: int | None = None,
    pending_only: bool = False,
    cursor: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Newest first. ``cursor`` is the ``received_at|lineage_id`` of the last row."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be an integer between 1 and 500.")
    if state is not None and state not in ET.LINEAGE_STATES:
        raise ValueError(f"Unknown lineage state: {state!r}")

    conditions: list[str] = []
    params: list[Any] = []

    if state:
        conditions.append("state = ?")
        params.append(state)
    if device_id:
        conditions.append("device_id = ?")
        params.append(device_id)
    if raw_record_id is not None:
        conditions.append("raw_record_id = ?")
        params.append(raw_record_id)
    if pending_only:
        conditions.append(f"state IN ({', '.join('?' for _ in ET.PENDING_STATES)})")
        params.extend(sorted(ET.PENDING_STATES))
    if cursor:
        try:
            received_at, last_id = cursor.rsplit("|", 1)
        except ValueError as exc:
            raise ValueError("Invalid cursor.") from exc
        conditions.append("(received_at < ? OR (received_at = ? AND lineage_id < ?))")
        params.extend([received_at, received_at, last_id])

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    connection = get_app_connection()
    try:
        rows = connection.execute(
            f"""
            SELECT * FROM telemetry_lineage {where}
            ORDER BY received_at DESC, lineage_id DESC LIMIT ?
            """,
            (*params, limit + 1),
        ).fetchall()
    finally:
        connection.close()

    has_more = len(rows) > limit
    rows = rows[:limit]

    return {
        "items": [_with_flags(dict(row)) for row in rows],
        "next_cursor": (
            f"{rows[-1]['received_at']}|{rows[-1]['lineage_id']}" if has_more and rows else None
        ),
    }


def summary() -> dict[str, Any]:
    connection = get_app_connection()
    try:
        counts = {
            row["state"]: row["n"]
            for row in connection.execute(
                "SELECT state, COUNT(*) AS n FROM telemetry_lineage GROUP BY state"
            )
        }
        oldest = connection.execute(
            f"""
            SELECT MIN(received_at) FROM telemetry_lineage
             WHERE state IN ({', '.join('?' for _ in ET.PENDING_STATES)})
            """,
            tuple(sorted(ET.PENDING_STATES)),
        ).fetchone()[0]
    finally:
        connection.close()

    by_state = {state: counts.get(state, 0) for state in ET.LINEAGE_STATES}
    total = sum(by_state.values())

    return {
        "total": total,
        "by_state": by_state,
        "in_main_dataset": sum(by_state[s] for s in ET.IN_DATASET_STATES),
        "pending": sum(by_state[s] for s in ET.PENDING_STATES),
        "oldest_pending_received_at": oldest,
    }


def reconcile(expected_raw_ids: list[int] | None = None) -> dict[str, Any]:
    """Check that every input has a visible, explicit state.

    With ``expected_raw_ids`` (for a controlled batch test) also reports raw
    ids that have no lineage row at all.
    """
    info = summary()
    connection = get_app_connection()
    try:
        pending = [
            dict(row)
            for row in connection.execute(
                f"""
                SELECT lineage_id, raw_record_id, state, received_at
                  FROM telemetry_lineage
                 WHERE state IN ({', '.join('?' for _ in ET.PENDING_STATES)})
                 ORDER BY received_at
                """,
                tuple(sorted(ET.PENDING_STATES)),
            )
        ]
        missing: list[int] = []
        if expected_raw_ids is not None:
            present = {
                row[0]
                for row in connection.execute(
                    "SELECT raw_record_id FROM telemetry_lineage WHERE raw_record_id IS NOT NULL"
                )
            }
            missing = sorted(set(expected_raw_ids) - present)
    finally:
        connection.close()

    info["pending_items"] = pending
    info["missing_raw_ids"] = missing
    info["fully_reconciled"] = not pending and not missing
    return info
