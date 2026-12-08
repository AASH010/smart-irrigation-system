"""Persistence for AI recommendations and what the backend decided about them."""

from __future__ import annotations

import json
import math
import time
import uuid
from typing import Any

from database.app_database import get_app_connection, transaction
from services import event_log
from services import event_types as ET

DECISION_STATUSES = (
    "pending", "accepted", "rejected", "advisory", "no_action", "user_accepted", "user_rejected",
)


def _iso(ts):
    return event_log.utc_iso(ts) if ts is not None else None


def _dict(row) -> dict[str, Any]:
    data = dict(row)
    try:
        data["trace"] = json.loads(data.pop("trace_json") or "null")
    except ValueError:
        data["trace"] = None
    data["created_at"] = _iso(data["created_ts"])
    data["user_response_at"] = _iso(data.get("user_response_ts"))
    return data


def create(
    *, device_id: str, recommendation: dict[str, Any], ai_status: str, telemetry_timestamp: int | None, mode: str | None,
    profile: dict | None, cycle_key: str | None, features: dict | None = None, now: float | None = None,
) -> str:
    """Store one recommendation (``irrigation_ai.recommendation.Recommendation.to_dict()``).

    Column use since plan change 001: ``predicted_class`` = recommendation type, ``confidence`` = probability that the start
    threshold is reached within 30 minutes (None when there is no prediction), ``trace_json`` = the full recommendation,
    the watering-cycle key used for de-duplication and the input features. Actual events are created ``pending`` (the
    DecisionEngine settles them); everything else is ``advisory``.
    """
    moment = now if now is not None else time.time()
    recommendation_id = uuid.uuid4().hex
    rtype = recommendation["type"]
    probs = recommendation.get("watering_need_probability") or {}
    confidence = probs.get("30")
    if confidence is not None and not math.isfinite(confidence):
        confidence = None
    versions = recommendation.get("model_versions") or {}
    decision = "pending" if recommendation.get("is_actual_event") else "advisory"
    trace = {"recommendation": recommendation, "cycle_key": cycle_key, "features": features}

    with transaction() as conn:
        conn.execute(
            """
            INSERT INTO ai_recommendations
                (recommendation_id, device_id, created_ts, telemetry_timestamp, model_name, model_version,
                 model_hash, predicted_class, confidence, ai_status, trace_json, decision_status,
                 decision_reason, mode, profile_id, profile_version, updated_ts)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (recommendation_id, device_id, moment, telemetry_timestamp, "irrigation_ai",
             ", ".join(f"{k}={v}" for k, v in sorted(versions.items())) or None, None,
             rtype, confidence, ai_status, json.dumps(trace, default=str, allow_nan=False), decision,
             recommendation.get("reason_code"), mode, profile["profile_id"] if profile else None,
             profile["version"] if profile else None, moment),
        )
        event_log.record_event(
            ET.AI_RECOMMENDATION if ai_status == "ok" else ET.AI_RECOMMENDATION_REJECTED,
            severity="info" if ai_status == "ok" else "warning",
            source_component="ai", device_id=device_id, recommendation_id=recommendation_id,
            status=ai_status, reason=recommendation.get("reason"),
            details={"type": rtype, "reason_code": recommendation.get("reason_code"), "reliability": recommendation.get("reliability"),
                     "is_actual_event": recommendation.get("is_actual_event"), "mode": mode, "cycle_key": cycle_key,
                     "model_versions": versions},
            conn=conn, now=moment,
        )
    return recommendation_id


def find_in_cycle(device_id: str, rtype: str, cycle_key: str | None, *, scan: int = 60) -> dict[str, Any] | None:
    """The newest recommendation of this type already issued in this watering cycle (de-duplication, plan 10.3)."""
    for item in list_recent(device_id=device_id, limit=scan):
        trace = item.get("trace") or {}
        if item.get("predicted_class") == rtype and trace.get("cycle_key") == cycle_key:
            return item
    return None


def set_decision(recommendation_id: str, status: str, reason: str | None = None,
                 command_id: str | None = None, now: float | None = None) -> None:
    if status not in DECISION_STATUSES:
        raise ValueError(f"Unknown decision status: {status!r}")
    moment = now if now is not None else time.time()
    with transaction() as conn:
        conn.execute(
            "UPDATE ai_recommendations SET decision_status = ?, decision_reason = COALESCE(?, decision_reason), "
            "command_id = COALESCE(?, command_id), updated_ts = ? WHERE recommendation_id = ?",
            (status, reason, command_id, moment, recommendation_id),
        )
        if status == "rejected":
            event_log.record_event(
                ET.AI_RECOMMENDATION_REJECTED, severity="warning", source_component="decision_engine",
                recommendation_id=recommendation_id, command_id=command_id, status=status, reason=reason,
                conn=conn, now=moment,
            )


def record_user_response(recommendation_id: str, response: str, *, command_id: str | None = None,
                         actor: str | None = None, now: float | None = None) -> None:
    if response not in ("accept", "reject"):
        raise ValueError("response must be 'accept' or 'reject'")
    moment = now if now is not None else time.time()
    status = "user_accepted" if response == "accept" else "user_rejected"
    with transaction() as conn:
        conn.execute(
            "UPDATE ai_recommendations SET user_response = ?, user_response_ts = ?, decision_status = ?, "
            "command_id = COALESCE(?, command_id), updated_ts = ? WHERE recommendation_id = ?",
            (response, moment, status, command_id, moment, recommendation_id),
        )
        event_log.record_event(
            ET.AI_RECOMMENDATION_USER_RESPONSE, source_component="api", user_id=actor,
            recommendation_id=recommendation_id, command_id=command_id, status=status,
            conn=conn, now=moment,
        )


def get(recommendation_id: str) -> dict[str, Any] | None:
    conn = get_app_connection()
    try:
        row = conn.execute("SELECT * FROM ai_recommendations WHERE recommendation_id = ?",
                           (recommendation_id,)).fetchone()
    finally:
        conn.close()
    return _dict(row) if row else None


def latest(device_id: str | None = None) -> dict[str, Any] | None:
    items = list_recent(device_id=device_id, limit=1)
    return items[0] if items else None


def list_recent(*, device_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    conn = get_app_connection()
    try:
        if device_id:
            rows = conn.execute(
                "SELECT * FROM ai_recommendations WHERE device_id = ? ORDER BY created_ts DESC, rowid DESC LIMIT ?",
                (device_id, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM ai_recommendations ORDER BY created_ts DESC, rowid DESC LIMIT ?", (limit,)
            ).fetchall()
    finally:
        conn.close()
    return [_dict(r) for r in rows]
