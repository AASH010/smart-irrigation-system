"""Health of the control-plane components (beyond database / MQTT TCP / devices).

Status vocabulary: ``up`` | ``degraded`` | ``down`` | ``unknown``.
``unknown`` means "nothing is running/known here" (for example the API runs
without the subscriber) and never degrades the overall status by itself.
``down`` means something that WAS running stopped reporting or failed.
No secrets and no raw exception text are exposed.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from services import event_log, heartbeat
from services.runtime import lease_holder

WORKER_STALE_S = 40.0
CONTROL_STALE_S = 30.0


def _c(status: str, detail: dict[str, Any] | None = None, error: str | None = None) -> dict[str, Any]:
    return {"status": status, "detail": detail or {}, "error": error}


def _age(beat: dict[str, Any] | None, now: float) -> float | None:
    return None if beat is None else round(now - beat["beat_ts"], 1)


def _raw_database() -> dict[str, Any]:
    try:
        from database.raw_database_manager import get_raw_database_paths

        paths = get_raw_database_paths()
        for path in paths:
            connection = sqlite3.connect(str(path), timeout=5)
            try:
                connection.execute("SELECT 1 FROM raw_telemetry LIMIT 1").fetchall()
            finally:
                connection.close()
        return _c("up", {"files": len(paths)})
    except Exception:  # noqa: BLE001
        return _c("down", error="Raw telemetry database check failed.")


def _subscriber(now: float) -> dict[str, Any]:
    lease = lease_holder("ingestion", now=now)
    beat = heartbeat.get_heartbeat("subscriber")
    detail = {
        "last_message_age_s": _age(beat, now),
        "messages_seen": ((beat or {}).get("details") or {}).get("messages_seen"),
    }
    if lease is not None:
        return _c("up", {**detail, "ingestion_lease_age_s": lease["age_s"]})
    if beat is not None:
        return _c("down", detail, "The ingestion process stopped renewing its lease.")
    return _c("unknown", {"note": "No subscriber has run against this database."})


def _worker(name: str, now: float) -> dict[str, Any]:
    beat = heartbeat.get_heartbeat(name)
    if beat is None:
        return _c("unknown", {"note": "No heartbeat recorded."})
    age = now - beat["beat_ts"]
    if beat["status"] != "up" or age > WORKER_STALE_S:
        return _c("down", {"age_s": round(age, 1)}, "Worker is not running.")
    return _c("up", {"age_s": round(age, 1)})


def _controller(now: float, tick_s: float) -> dict[str, Any]:
    lease = lease_holder("control", now=now)
    beat = heartbeat.get_heartbeat("pump_controller")
    if beat is None:
        return _c("unknown", {"note": "No process has owned pump control yet."})
    age = now - beat["beat_ts"]
    stale_after = max(CONTROL_STALE_S, tick_s * 5)
    if age > stale_after:
        return _c("down", {"age_s": round(age, 1)},
                  "Nothing is processing pump acknowledgements or running the safety watchdog.")
    connected = bool((beat.get("details") or {}).get("bus_connected"))
    return _c("up" if connected else "degraded",
              {"age_s": round(age, 1), "mqtt_connected": connected,
               "owner_pid": lease["pid"] if lease else None},
              None if connected else "Controller is running but its MQTT connection is down.")


def _actuator(now: float) -> dict[str, Any]:
    from database.app_database import get_app_connection

    conn = get_app_connection()
    try:
        rows = conn.execute(
            "SELECT status, created_ts FROM pump_commands WHERE status != 'rejected' "
            "ORDER BY created_ts DESC LIMIT 5"
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        return _c("unknown", {"note": "No pump command has been sent yet."})

    bad = [r for r in rows if r["status"] in ("timed_out", "failed")]
    detail = {"recent": [r["status"] for r in rows], "last_command_age_s": round(now - rows[0]["created_ts"], 1)}
    if len(rows) >= 3 and all(r["status"] in ("timed_out", "failed") for r in rows[:3]):
        return _c("down", detail, "The last commands were never acknowledged.")
    if bad:
        return _c("degraded", detail, "Some recent commands failed or were not acknowledged.")
    return _c("up", detail)


def _ai(plane) -> dict[str, Any]:
    try:
        info = plane.ai.status()
    except Exception:  # noqa: BLE001
        return _c("down", error="AI status check failed.")

    from services import settings_service
    if not settings_service.ai_enabled():
        return _c("up", {"enabled": False}, "AI is turned off by the user; rule-based control and the actual start/stop notices are unaffected.")
    detail = {"model_versions": info.get("model_versions"), "tasks": info.get("tasks"), "last_error": info.get("last_error")}
    if not info.get("available"):
        # The AI only predicts; control (AUTO, MANUAL, safety) is rule-based, so an AI outage degrades advice, never control.
        return _c("degraded", detail, "AI predictions are unavailable; rule-based control continues.")
    return _c("up", detail)


def _event_log() -> dict[str, Any]:
    audit = event_log.audit_health()
    detail = {"failures": audit["failures"], "pending_fallback_events": audit["pending_fallback_events"]}
    if audit["ok"] and audit["failures"] == 0:
        return _c("up", detail)
    if audit["pending_fallback_events"] > 0:
        return _c("degraded", detail, "Some audit events are only in the fallback file; replay them.")
    return _c("degraded", detail, "Audit writes failed earlier; check the database.")


def _alert_scheduler(now: float, tick_s: float) -> dict[str, Any]:
    beat = heartbeat.get_heartbeat("alert_scheduler")
    if beat is None:
        return _c("unknown", {"note": "Scheduler has not run."})
    age = now - beat["beat_ts"]
    if age > max(CONTROL_STALE_S, tick_s * 5):
        return _c("down", {"age_s": round(age, 1)}, "Alert deadlines are not being processed.")
    return _c("up", {"age_s": round(age, 1)})


def collect(plane=None, now: float | None = None) -> dict[str, dict[str, Any]]:
    now = now if now is not None else time.time()
    tick_s = getattr(plane, "tick_interval_s", 2.0) if plane is not None else 2.0

    components: dict[str, dict[str, Any]] = {}
    checks = {
        "raw_database": lambda: _raw_database(),
        "subscriber": lambda: _subscriber(now),
        "invalid_processor": lambda: _worker("invalid_processor", now),
        "failed_recovery": lambda: _worker("failed_recovery", now),
        "pump_controller": lambda: _controller(now, tick_s),
        "actuator": lambda: _actuator(now),
        "ai": (lambda: _ai(plane)) if plane is not None else (lambda: _c("unknown")),
        "event_log": lambda: _event_log(),
        "alert_scheduler": lambda: _alert_scheduler(now, tick_s),
    }
    for name, check in checks.items():
        try:
            components[name] = check()
        except Exception:  # noqa: BLE001
            components[name] = _c("down", error="Component check failed.")
    return components


def worst(components: dict[str, dict[str, Any]]) -> str | None:
    """'down' | 'degraded' | None - what the components imply for overall health."""
    states = {c["status"] for c in components.values()}
    if "down" in states:
        return "down"
    if "degraded" in states:
        return "degraded"
    return None
