"""Control-plane view of the latest valid telemetry per device."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

from database.app_database import get_app_connection

FUTURE_SKEW_TOLERANCE_S = 300


@dataclass(frozen=True)
class TelemetrySnapshot:
    device_id: str
    timestamp: int
    moisture: float | None
    temperature: float | None
    ph: float | None
    ec: float | None
    nitrogen: float | None
    phosphorus: float | None
    potassium: float | None
    pump_state: bool
    received_ts: float

    @classmethod
    def from_dict(cls, data: dict[str, Any], received_ts: float | None = None) -> "TelemetrySnapshot":
        """Build from the canonical nested telemetry (``Telemetry.model_dump()``)."""
        sensors = data["sensors"]
        return cls(
            device_id=data["device_id"],
            timestamp=int(data["timestamp"]),
            moisture=_num(sensors.get("soil_moisture_pct")),
            temperature=_num(sensors.get("soil_temperature_c")),
            ph=_num(sensors.get("soil_ph")),
            ec=_num(sensors.get("soil_ec_us_cm")),
            nitrogen=_num(sensors.get("nitrogen_mg_kg")),
            phosphorus=_num(sensors.get("phosphorus_mg_kg")),
            potassium=_num(sensors.get("potassium_mg_kg")),
            pump_state=bool(data["actuators"]["pump_state"]),
            received_ts=received_ts if received_ts is not None else time.time(),
        )

    @classmethod
    def from_row(cls, row) -> "TelemetrySnapshot":
        return cls(
            device_id=row["device_id"], timestamp=row["last_timestamp"],
            moisture=row["moisture"], temperature=row["temperature"], ph=row["ph"], ec=row["ec"],
            nitrogen=row["nitrogen"], phosphorus=row["phosphorus"], potassium=row["potassium"],
            pump_state=bool(row["pump_state"]), received_ts=row["last_received_ts"],
        )


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def upsert(snapshot: TelemetrySnapshot) -> bool:
    """Store ``snapshot`` unless it is older than what we already hold.

    Returns True when the stored state changed (i.e. the reading is newer).
    """
    conn = get_app_connection()
    try:
        cursor = conn.execute(
            """
            INSERT INTO device_state
                (device_id, last_timestamp, last_received_ts, moisture, temperature, ph, ec,
                 nitrogen, phosphorus, potassium, pump_state)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
                last_timestamp = excluded.last_timestamp,
                last_received_ts = excluded.last_received_ts,
                moisture = excluded.moisture, temperature = excluded.temperature,
                ph = excluded.ph, ec = excluded.ec, nitrogen = excluded.nitrogen,
                phosphorus = excluded.phosphorus, potassium = excluded.potassium,
                pump_state = excluded.pump_state
            WHERE excluded.last_timestamp > device_state.last_timestamp
            """,
            (
                snapshot.device_id, snapshot.timestamp, snapshot.received_ts, snapshot.moisture,
                snapshot.temperature, snapshot.ph, snapshot.ec, snapshot.nitrogen, snapshot.phosphorus,
                snapshot.potassium, int(snapshot.pump_state),
            ),
        )
        return cursor.rowcount == 1
    finally:
        conn.close()


def get(device_id: str) -> TelemetrySnapshot | None:
    conn = get_app_connection()
    try:
        row = conn.execute("SELECT * FROM device_state WHERE device_id = ?", (device_id,)).fetchone()
    finally:
        conn.close()
    return TelemetrySnapshot.from_row(row) if row else None


def known_devices() -> list[str]:
    conn = get_app_connection()
    try:
        rows = conn.execute(
            "SELECT device_id FROM device_state ORDER BY last_received_ts DESC"
        ).fetchall()
    finally:
        conn.close()
    return [row["device_id"] for row in rows]


def default_device() -> str | None:
    """The most recently active device (single-station prototype)."""
    devices = known_devices()
    return devices[0] if devices else None


def freshness(snapshot: TelemetrySnapshot | None, limit_s: int | None, now: float) -> dict[str, Any]:
    """Describe telemetry freshness: status is fresh|stale|missing|invalid."""
    if snapshot is None:
        return {"status": "missing", "age_s": None, "last_timestamp": None, "limit_s": limit_s}

    age = now - snapshot.timestamp
    if age < -FUTURE_SKEW_TOLERANCE_S:
        status = "invalid"  # device clock far in the future
    elif limit_s is not None and age > limit_s:
        status = "stale"
    else:
        status = "fresh"

    return {"status": status, "age_s": round(age, 1), "last_timestamp": snapshot.timestamp, "limit_s": limit_s}


def moisture_usable(snapshot: TelemetrySnapshot | None) -> bool:
    return (
        snapshot is not None
        and snapshot.moisture is not None
        and 0.0 <= snapshot.moisture <= 100.0
    )
