"""Component heartbeats stored in the application database.

Workers and services call :func:`beat`; the health endpoint reads them.
Because they live in the database, a heartbeat written by the subscriber
process is visible to a separate API process.
"""

from __future__ import annotations

import json
import time
from typing import Any

from database.app_database import get_app_connection


def beat(
    component: str,
    status: str = "up",
    details: dict[str, Any] | None = None,
    *,
    now: float | None = None,
) -> bool:
    """Record a heartbeat. Never raises."""
    connection = None
    try:
        connection = get_app_connection()
        connection.execute(
            """
            INSERT INTO component_heartbeats (component, status, beat_ts, details_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(component) DO UPDATE SET
                status = excluded.status,
                beat_ts = excluded.beat_ts,
                details_json = excluded.details_json
            """,
            (
                component,
                status,
                now if now is not None else time.time(),
                json.dumps(details, default=str) if details else None,
            ),
        )
        return True
    except Exception:  # noqa: BLE001
        return False
    finally:
        if connection is not None:
            connection.close()


def get_heartbeat(component: str) -> dict[str, Any] | None:
    connection = get_app_connection()
    try:
        row = connection.execute(
            "SELECT * FROM component_heartbeats WHERE component = ?", (component,)
        ).fetchone()
    finally:
        connection.close()

    if row is None:
        return None

    data = dict(row)
    try:
        data["details"] = json.loads(data.pop("details_json") or "null")
    except ValueError:
        data["details"] = None
    return data


def all_heartbeats() -> dict[str, dict[str, Any]]:
    connection = get_app_connection()
    try:
        rows = connection.execute("SELECT component FROM component_heartbeats").fetchall()
    finally:
        connection.close()
    return {row["component"]: get_heartbeat(row["component"]) for row in rows}
