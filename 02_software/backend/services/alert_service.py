"""Persistent alerts with deadlines, de-duplication and an audit trail.

Two categories:

``action_required``  WATERING_REQUIRED / STOP_WATERING - ask the user to act
                     before ``deadline_at`` (MANUAL mode).
``notice``           informational or fault notices (stale sensor, AI
                     unavailable, pump unconfirmed, Manual Assist acted ...).

De-duplication: at most one OPEN alert per (device, type, watering cycle).
After an alert is resolved/expired the next occurrence in the same cycle gets
``escalation_level + 1`` (a re-arm), so repeated telemetry never spams but an
unanswered or recurring problem is raised again.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from typing import Any, Callable

from database.app_database import get_app_connection, transaction
from services import event_log
from services import event_types as ET

WATERING_REQUIRED = "WATERING_REQUIRED"
WATERING_SOON = "WATERING_SOON"          # AI proactive notice; the actual start event is WATERING_REQUIRED (Backend rules)
STOP_WATERING = "STOP_WATERING"
SENSOR_STALE = "SENSOR_STALE"
AI_UNAVAILABLE = "AI_UNAVAILABLE"
AI_LOW_CONFIDENCE = "AI_LOW_CONFIDENCE"
PUMP_UNCONFIRMED = "PUMP_UNCONFIRMED"
PUMP_STATE_MISMATCH_ALERT = "PUMP_STATE_MISMATCH"
MANUAL_ASSIST_ACTED = "MANUAL_ASSIST_ACTED"
SAFETY_STOP_ALERT = "SAFETY_STOP"

ACTION_TYPES = (WATERING_REQUIRED, STOP_WATERING)
NOTICE_TYPES = (WATERING_SOON, SENSOR_STALE, AI_UNAVAILABLE, AI_LOW_CONFIDENCE, PUMP_UNCONFIRMED,
                PUMP_STATE_MISMATCH_ALERT, MANUAL_ASSIST_ACTED, SAFETY_STOP_ALERT)
ALL_TYPES = ACTION_TYPES + NOTICE_TYPES

ACTIVE, ACKNOWLEDGED, ACTION_TAKEN = "active", "acknowledged", "action_taken"
EXPIRED, RESOLVED, CANCELLED = "expired", "resolved", "cancelled"
OPEN_STATUSES = (ACTIVE, ACKNOWLEDGED, ACTION_TAKEN)
ALL_STATUSES = OPEN_STATUSES + (EXPIRED, RESOLVED, CANCELLED)

RECOMMENDED_ACTION = {WATERING_REQUIRED: "pump_on", STOP_WATERING: "pump_off"}


class AlertError(ValueError):
    pass


def _iso(ts):
    return event_log.utc_iso(ts) if ts is not None else None


def _to_dict(row) -> dict[str, Any]:
    data = dict(row)
    for key in ("created_ts", "deadline_ts", "acknowledged_ts", "resolved_ts", "updated_ts"):
        data[key.replace("_ts", "_at")] = _iso(data.get(key))
    try:
        data["resolution_details"] = json.loads(data.pop("resolution_json") or "null")
    except ValueError:
        data["resolution_details"] = None
    return data


class AlertService:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock

    # ------------------------------------------------------------------ create
    def create(
        self,
        alert_type: str,
        device_id: str,
        *,
        message: str,
        severity: str = "warning",
        cycle_key: str = "-",
        profile: dict | None = None,
        moisture: float | None = None,
        threshold: float | None = None,
        deadline_s: float | None = None,
        recommendation_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Create an alert unless an open one exists for the same (device, type, cycle)."""
        if alert_type not in ALL_TYPES:
            raise AlertError(f"Unknown alert type: {alert_type!r}")

        now = self._clock()
        category = "action_required" if alert_type in ACTION_TYPES else "notice"
        alert_id = uuid.uuid4().hex

        try:
            with transaction() as conn:
                open_row = conn.execute(
                    f"SELECT 1 FROM alerts WHERE device_id = ? AND type = ? AND cycle_key = ? "
                    f"AND status IN ({', '.join('?' for _ in OPEN_STATUSES)})",
                    (device_id, alert_type, cycle_key, *OPEN_STATUSES),
                ).fetchone()
                if open_row is not None:
                    return None

                level = conn.execute(
                    "SELECT COALESCE(MAX(escalation_level), -1) + 1 FROM alerts "
                    "WHERE device_id = ? AND type = ? AND cycle_key = ?",
                    (device_id, alert_type, cycle_key),
                ).fetchone()[0]

                conn.execute(
                    """
                    INSERT INTO alerts
                        (alert_id, type, category, severity, device_id, profile_id, profile_version, cycle_key,
                         escalation_level, status, message, created_ts, deadline_ts, moisture_pct, threshold_pct,
                         recommended_action, recommendation_id, updated_ts)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (alert_id, alert_type, category, severity, device_id,
                     profile["profile_id"] if profile else None, profile["version"] if profile else None,
                     cycle_key, level, ACTIVE, message, now,
                     now + deadline_s if deadline_s else None, moisture, threshold,
                     RECOMMENDED_ACTION.get(alert_type), recommendation_id, now),
                )
                event_log.record_event(
                    ET.ALERT_CREATED, severity=severity, source_component="alerts", device_id=device_id,
                    alert_id=alert_id, recommendation_id=recommendation_id, status=ACTIVE, reason=message,
                    details={"type": alert_type, "escalation_level": level, "moisture_pct": moisture,
                             "threshold_pct": threshold, "deadline_s": deadline_s, "cycle_key": cycle_key},
                    conn=conn, now=now,
                )
        except sqlite3.IntegrityError:
            return None  # lost a race with another creator: still de-duplicated

        return self.get(alert_id)

    # ------------------------------------------------------------------ read
    def get(self, alert_id: str) -> dict[str, Any] | None:
        conn = get_app_connection()
        try:
            row = conn.execute("SELECT * FROM alerts WHERE alert_id = ?", (alert_id,)).fetchone()
        finally:
            conn.close()
        return _to_dict(row) if row else None

    def list(self, *, status: str | None = None, device_id: str | None = None,
             alert_type: str | None = None, category: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if status and status != "open" and status not in ALL_STATUSES:
            raise AlertError(f"Unknown status: {status!r}")
        conditions, params = [], []
        if status == "open":
            conditions.append(f"status IN ({', '.join('?' for _ in OPEN_STATUSES)})")
            params.extend(OPEN_STATUSES)
        elif status:
            conditions.append("status = ?")
            params.append(status)
        for column, value in (("device_id", device_id), ("type", alert_type), ("category", category)):
            if value:
                conditions.append(f"{column} = ?")
                params.append(value)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        conn = get_app_connection()
        try:
            rows = conn.execute(
                f"SELECT * FROM alerts {where} ORDER BY created_ts DESC, rowid DESC LIMIT ?", (*params, limit)
            ).fetchall()
        finally:
            conn.close()
        return [_to_dict(r) for r in rows]

    def open_for(self, device_id: str, alert_type: str) -> list[dict[str, Any]]:
        conn = get_app_connection()
        try:
            rows = conn.execute(
                f"SELECT * FROM alerts WHERE device_id = ? AND type = ? "
                f"AND status IN ({', '.join('?' for _ in OPEN_STATUSES)}) ORDER BY created_ts",
                (device_id, alert_type, *OPEN_STATUSES),
            ).fetchall()
        finally:
            conn.close()
        return [_to_dict(r) for r in rows]

    def due(self, now: float | None = None) -> list[dict[str, Any]]:
        """Open action alerts whose deadline has passed."""
        moment = now if now is not None else self._clock()
        conn = get_app_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM alerts WHERE status IN (?, ?) AND deadline_ts IS NOT NULL AND deadline_ts <= ? "
                "ORDER BY deadline_ts", (ACTIVE, ACKNOWLEDGED, moment),
            ).fetchall()
        finally:
            conn.close()
        return [_to_dict(r) for r in rows]

    # ------------------------------------------------------------------ transitions
    def _transition(self, alert_id: str, new_status: str, event_type: str, *, allowed_from: tuple[str, ...],
                    resolution: str | None = None, details: dict | None = None, command_id: str | None = None,
                    actor: str | None = None, severity: str = "info") -> dict[str, Any] | None:
        now = self._clock()
        with transaction() as conn:
            row = conn.execute("SELECT * FROM alerts WHERE alert_id = ?", (alert_id,)).fetchone()
            if row is None or row["status"] not in allowed_from:
                return None
            conn.execute(
                "UPDATE alerts SET status = ?, resolution = COALESCE(?, resolution), "
                "resolution_json = COALESCE(?, resolution_json), command_id = COALESCE(?, command_id), "
                "resolved_ts = CASE WHEN ? IN ('expired','resolved','cancelled') THEN ? ELSE resolved_ts END, "
                "acknowledged_ts = CASE WHEN ? = 'acknowledged' THEN ? ELSE acknowledged_ts END, "
                "updated_ts = ? WHERE alert_id = ?",
                (new_status, resolution, json.dumps(details, default=str) if details else None, command_id,
                 new_status, now, new_status, now, now, alert_id),
            )
            event_log.record_event(
                event_type, severity=severity, source_component="alerts", device_id=row["device_id"],
                alert_id=alert_id, command_id=command_id, user_id=actor, status=new_status, reason=resolution,
                details={"type": row["type"], **(details or {})}, conn=conn, now=now,
            )
        return self.get(alert_id)

    def acknowledge(self, alert_id: str, actor: str | None = None) -> dict[str, Any]:
        result = self._transition(alert_id, ACKNOWLEDGED, ET.ALERT_ACKNOWLEDGED, allowed_from=(ACTIVE,),
                                  actor=actor, resolution="acknowledged_by_user")
        if result is None:
            current = self.get(alert_id)
            if current is None:
                raise AlertError("Alert not found.")
            raise AlertError(f"Alert is {current['status']}; only active alerts can be acknowledged.")
        return result

    def mark_action(self, alert_id: str, command_id: str, *, resolution: str, actor: str | None = None,
                    details: dict | None = None) -> dict[str, Any] | None:
        return self._transition(alert_id, ACTION_TAKEN, ET.ALERT_ACTION_TAKEN,
                                allowed_from=(ACTIVE, ACKNOWLEDGED), resolution=resolution,
                                details=details, command_id=command_id, actor=actor)

    def resolve(self, alert_id: str, resolution: str, details: dict | None = None) -> dict[str, Any] | None:
        return self._transition(alert_id, RESOLVED, ET.ALERT_RESOLVED, allowed_from=OPEN_STATUSES,
                                resolution=resolution, details=details)

    def expire(self, alert_id: str, resolution: str, details: dict | None = None) -> dict[str, Any] | None:
        return self._transition(alert_id, EXPIRED, ET.ALERT_EXPIRED, allowed_from=(ACTIVE, ACKNOWLEDGED),
                                resolution=resolution, details=details, severity="warning")

    def cancel(self, alert_id: str, reason: str) -> dict[str, Any] | None:
        return self._transition(alert_id, CANCELLED, ET.ALERT_CANCELLED, allowed_from=OPEN_STATUSES,
                                resolution=reason)

    def cancel_open(self, reason: str, *, device_id: str | None = None,
                    types: tuple[str, ...] = ACTION_TYPES) -> int:
        count = 0
        for alert in self.list(status="open", device_id=device_id, limit=500):
            if alert["type"] in types and self.cancel(alert["alert_id"], reason):
                count += 1
        return count

    def resolve_open(self, device_id: str, alert_type: str, resolution: str, details: dict | None = None) -> int:
        count = 0
        for alert in self.open_for(device_id, alert_type):
            if self.resolve(alert["alert_id"], resolution, details):
                count += 1
        return count
