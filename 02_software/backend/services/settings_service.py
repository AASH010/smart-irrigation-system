"""Database-backed settings, operating mode and the versioned plant profile.

Nothing in here invents agronomic values: a plant profile only exists once a
user (or an explicitly labelled seed) has saved a *complete, validated* one.
Every change is attributable, timestamped and written to the unified event
log in the same transaction as the change itself.
"""

from __future__ import annotations

import json
import math
import time
from typing import Any

from database.app_database import get_app_connection, transaction
from services import event_log
from services import event_types as ET

MODES = ("AUTO", "MANUAL")
DEFAULT_MODE = "AUTO"  # first-time default (plan decision #2)
PROFILE_SOURCES = ("default", "user", "ai_suggested")
DEFAULT_PROFILE_ID = "default"
# AI general settings (plan change 001): the AI has exactly two user settings, both on/off. They are system settings,
# NOT plant-profile fields. The early-warning switch depends on the master switch (see ai_settings_view()).
DEFAULT_AI_ENABLED = True
DEFAULT_AI_EARLY_WARNING = True

KEY_MODE = "mode"
KEY_MANUAL_ASSIST = "manual_assist_enabled"
KEY_ACTIVE_PROFILE = "active_profile_id"
KEY_AI_ENABLED = "ai_enabled"
KEY_AI_EARLY_WARNING = "ai_early_warning_enabled"
KEY_EMERGENCY_STOP = "emergency_stop"

MAX_TIMER_S = 86_400


class ProfileValidationError(ValueError):
    """Raised with a list of ``{"field": ..., "message": ...}`` problems."""

    def __init__(self, errors: list[dict[str, str]]) -> None:
        self.errors = errors
        super().__init__("; ".join(f"{e['field']}: {e['message']}" for e in errors))


class SettingsError(ValueError):
    """Invalid setting key/value."""


class SettingsDependencyError(SettingsError):
    """A setting cannot be changed because the setting it depends on is off (it is shown disabled in the UI)."""

    def __init__(self, setting: str, depends_on: str, message: str) -> None:
        self.setting, self.depends_on = setting, depends_on
        super().__init__(message)


def _iso() -> str:
    return event_log.utc_iso()


# --------------------------------------------------------------------------- #
# Generic key/value settings
# --------------------------------------------------------------------------- #


def _read_setting(conn, key: str) -> tuple[Any, bool]:
    row = conn.execute("SELECT value_json FROM system_settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return None, False
    return json.loads(row["value_json"]), True


def get_setting(key: str, default: Any = None) -> Any:
    conn = get_app_connection()
    try:
        value, found = _read_setting(conn, key)
    finally:
        conn.close()
    return value if found else default


def set_setting(
    key: str,
    value: Any,
    *,
    actor: str | None = None,
    reason: str | None = None,
    event_type: str = ET.SETTING_CHANGED,
    extra_details: dict[str, Any] | None = None,
    severity: str = "info",
) -> dict[str, Any]:
    """Persist a setting and log ``old -> new`` atomically. Returns the change."""
    with transaction() as conn:
        old, existed = _read_setting(conn, key)
        conn.execute(
            """
            INSERT INTO system_settings (key, value_json, updated_at, updated_by)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (key, json.dumps(value), _iso(), actor),
        )
        event_log.record_event(
            event_type,
            severity=severity,
            source_component="settings",
            status="changed" if old != value else "unchanged",
            reason=reason,
            user_id=actor,
            details={"key": key, "old": old if existed else None, "new": value, **(extra_details or {})},
            conn=conn,
        )
    return {"key": key, "old": old if existed else None, "new": value, "changed": old != value}


# --------------------------------------------------------------------------- #
# Operating mode
# --------------------------------------------------------------------------- #


def get_mode() -> dict[str, Any]:
    """Return ``{"mode": "AUTO"|"MANUAL", "is_default": bool, ...}``."""
    conn = get_app_connection()
    try:
        row = conn.execute(
            "SELECT value_json, updated_at, updated_by FROM system_settings WHERE key = ?",
            (KEY_MODE,),
        ).fetchone()
    finally:
        conn.close()

    if row is None:
        return {"mode": DEFAULT_MODE, "is_default": True, "updated_at": None, "updated_by": None}

    mode = json.loads(row["value_json"])
    if mode not in MODES:  # defensive: never run in an unknown mode
        return {"mode": "MANUAL", "is_default": False, "updated_at": row["updated_at"],
                "updated_by": row["updated_by"], "warning": "stored mode invalid; using MANUAL"}
    return {"mode": mode, "is_default": False, "updated_at": row["updated_at"], "updated_by": row["updated_by"]}


def current_mode() -> str:
    return get_mode()["mode"]


def persist_mode(mode: str, *, actor: str | None = None, reason: str | None = None,
                 details: dict[str, Any] | None = None) -> dict[str, Any]:
    """Persist the mode (no readiness checks - see ModeManager)."""
    if mode not in MODES:
        raise SettingsError(f"mode must be one of {MODES}")
    return set_setting(
        KEY_MODE, mode, actor=actor, reason=reason,
        event_type=ET.MODE_CHANGED, extra_details=details,
    )


# --------------------------------------------------------------------------- #
# Simple typed settings
# --------------------------------------------------------------------------- #


def manual_assist_enabled() -> bool:
    return bool(get_setting(KEY_MANUAL_ASSIST, False))


def set_manual_assist(enabled: Any, *, actor: str | None = None) -> dict[str, Any]:
    if not isinstance(enabled, bool):
        raise SettingsError("manual_assist_enabled must be a boolean.")
    return set_setting(KEY_MANUAL_ASSIST, enabled, actor=actor)


def _stored_bool(key: str, default: bool) -> bool:
    value = get_setting(key, default)
    return value if isinstance(value, bool) else default      # a corrupt stored value falls back to the default


def ai_enabled() -> bool:
    """Master AI switch. Off: no predictions, no forecast and no early warning; rule-based control and the actual
    start/stop notifications are unaffected."""
    return _stored_bool(KEY_AI_ENABLED, DEFAULT_AI_ENABLED)


def set_ai_enabled(value: Any, *, actor: str | None = None) -> dict[str, Any]:
    if not isinstance(value, bool):
        raise SettingsError("ai_enabled must be a boolean.")
    return set_setting(KEY_AI_ENABLED, value, actor=actor)


def ai_early_warning_stored() -> bool:
    """What the user chose last. It is kept while the AI is off, so turning the AI back on restores it."""
    return _stored_bool(KEY_AI_EARLY_WARNING, DEFAULT_AI_EARLY_WARNING)


def ai_early_warning_active() -> bool:
    """True only when the AI is on AND the early-warning switch is on."""
    return ai_enabled() and ai_early_warning_stored()


def set_ai_early_warning_enabled(value: Any, *, actor: str | None = None) -> dict[str, Any]:
    if not isinstance(value, bool):
        raise SettingsError("ai_early_warning_enabled must be a boolean.")
    if not ai_enabled():
        raise SettingsDependencyError(
            KEY_AI_EARLY_WARNING, KEY_AI_ENABLED,
            "ai_early_warning_enabled cannot be changed while the AI is off. Turn the AI on first.")
    return set_setting(KEY_AI_EARLY_WARNING, value, actor=actor)


AI_EARLY_WARNING_DISABLED_REASON = "Turn on AI to change this setting."


def ai_settings_view() -> dict[str, Any]:
    """What a settings screen needs: the value, whether it can be edited, and why not (dependent setting pattern)."""
    on = ai_enabled()
    stored = ai_early_warning_stored()
    return {
        "ai_enabled": {"value": on, "editable": True},
        "ai_early_warning_enabled": {
            "value": stored,                      # the remembered choice, shown (dimmed) even while the AI is off
            "active": on and stored,              # what the system actually does right now
            "editable": on,
            "depends_on": KEY_AI_ENABLED,
            "disabled_reason": None if on else AI_EARLY_WARNING_DISABLED_REASON,
        },
    }


def emergency_stop_active() -> bool:
    return bool(get_setting(KEY_EMERGENCY_STOP, False))


def set_emergency_stop(active: bool, *, actor: str | None = None, reason: str | None = None) -> dict[str, Any]:
    return set_setting(
        KEY_EMERGENCY_STOP, bool(active), actor=actor, reason=reason,
        event_type=ET.PUMP_EMERGENCY_STOP if active else ET.PUMP_EMERGENCY_STOP_CLEARED,
        severity="critical" if active else "warning",
    )


# --------------------------------------------------------------------------- #
# Plant profile (versioned, immutable snapshots)
# --------------------------------------------------------------------------- #

_TEXT_FIELDS = ("plant_type", "growth_stage", "soil_type", "growing_context", "notes")
_REQUIRED_NUMBER_FIELDS = ("moisture_start_pct", "moisture_stop_pct")
_REQUIRED_TIMER_FIELDS = (
    "sensor_freshness_s",
    "max_runtime_s",
    "min_off_s",
    "manual_assist_start_grace_s",
    "manual_assist_stop_grace_s",
)
_TIMER_MIN = {"sensor_freshness_s": 5}
PROFILE_INPUT_FIELDS = (
    "name", *_TEXT_FIELDS, *_REQUIRED_NUMBER_FIELDS, *_REQUIRED_TIMER_FIELDS, "daily_cap_s",
)
_PROFILE_DB_FIELDS = (
    "profile_id", "version", "name", "plant_type", "growth_stage", "soil_type", "growing_context",
    "moisture_start_pct", "moisture_stop_pct", "sensor_freshness_s", "max_runtime_s", "min_off_s",
    "manual_assist_start_grace_s", "manual_assist_stop_grace_s", "daily_cap_s", "source", "notes",
    "created_at", "created_by",
)


def _is_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _as_timer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return None


def validate_profile(data: dict[str, Any]) -> list[dict[str, str]]:
    """Return a list of validation errors (empty list = valid)."""
    errors: list[dict[str, str]] = []

    def err(field: str, message: str) -> None:
        errors.append({"field": field, "message": message})

    if not isinstance(data, dict):
        return [{"field": "profile", "message": "must be an object"}]

    unknown = set(data) - set(PROFILE_INPUT_FIELDS) - {"source", "profile_id"}
    for field in sorted(unknown):
        err(field, "unknown field")

    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        err("name", "required text, 1-80 characters")

    for field in _TEXT_FIELDS:
        value = data.get(field)
        if value is not None and (not isinstance(value, str) or len(value) > 500):
            err(field, "must be text of at most 500 characters")

    for field in _REQUIRED_NUMBER_FIELDS:
        value = data.get(field)
        if not _is_number(value):
            err(field, "required number")
        elif not 0 < value < 100 if field == "moisture_start_pct" else not 0 < value <= 100:
            err(field, "must be within 0-100 percent (start: exclusive of 0 and 100)")

    start, stop = data.get("moisture_start_pct"), data.get("moisture_stop_pct")
    if _is_number(start) and _is_number(stop) and not start < stop:
        err("moisture_stop_pct", "must be greater than moisture_start_pct (hysteresis)")

    timers: dict[str, int] = {}
    for field in _REQUIRED_TIMER_FIELDS:
        timer = _as_timer(data.get(field))
        minimum = _TIMER_MIN.get(field, 1)
        if timer is None:
            err(field, "required whole number of seconds")
        elif not minimum <= timer <= MAX_TIMER_S:
            err(field, f"must be between {minimum} and {MAX_TIMER_S} seconds")
        else:
            timers[field] = timer

    cap = data.get("daily_cap_s")
    if cap is not None:
        cap_value = _as_timer(cap)
        if cap_value is None or not 1 <= cap_value <= MAX_TIMER_S:
            err("daily_cap_s", f"must be a whole number of seconds between 1 and {MAX_TIMER_S}")
        elif "max_runtime_s" in timers and cap_value < timers["max_runtime_s"]:
            err("daily_cap_s", "must be at least max_runtime_s")

    source = data.get("source", "user")
    if source not in PROFILE_SOURCES:
        err("source", f"must be one of {PROFILE_SOURCES}")

    return errors


def _row_to_profile(row) -> dict[str, Any]:
    return {field: row[field] for field in _PROFILE_DB_FIELDS}


def get_active_profile() -> dict[str, Any] | None:
    conn = get_app_connection()
    try:
        profile_id, found = _read_setting(conn, KEY_ACTIVE_PROFILE)
        if not found:
            return None
        row = conn.execute(
            "SELECT * FROM plant_profiles WHERE profile_id = ? ORDER BY version DESC LIMIT 1",
            (profile_id,),
        ).fetchone()
    finally:
        conn.close()
    return _row_to_profile(row) if row else None


def list_profile_versions(profile_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    conn = get_app_connection()
    try:
        if profile_id is None:
            profile_id, _ = _read_setting(conn, KEY_ACTIVE_PROFILE)
        if profile_id is None:
            return []
        rows = conn.execute(
            "SELECT * FROM plant_profiles WHERE profile_id = ? ORDER BY version DESC LIMIT ?",
            (profile_id, limit),
        ).fetchall()
    finally:
        conn.close()
    return [_row_to_profile(row) for row in rows]


def save_profile(
    data: dict[str, Any],
    *,
    actor: str | None = None,
    profile_id: str | None = None,
) -> dict[str, Any]:
    """Validate and store a NEW immutable version; it becomes the active profile."""
    errors = validate_profile(data)
    if errors:
        raise ProfileValidationError(errors)

    pid = profile_id or data.get("profile_id") or DEFAULT_PROFILE_ID
    source = data.get("source", "user")

    with transaction() as conn:
        previous = conn.execute(
            "SELECT * FROM plant_profiles WHERE profile_id = ? ORDER BY version DESC LIMIT 1", (pid,)
        ).fetchone()
        version = (previous["version"] + 1) if previous else 1

        values = {
            "profile_id": pid,
            "version": version,
            "name": data["name"].strip(),
            "plant_type": data.get("plant_type"),
            "growth_stage": data.get("growth_stage"),
            "soil_type": data.get("soil_type"),
            "growing_context": data.get("growing_context"),
            "moisture_start_pct": float(data["moisture_start_pct"]),
            "moisture_stop_pct": float(data["moisture_stop_pct"]),
            **{f: _as_timer(data[f]) for f in _REQUIRED_TIMER_FIELDS},
            "daily_cap_s": _as_timer(data["daily_cap_s"]) if data.get("daily_cap_s") is not None else None,
            "source": source,
            "notes": data.get("notes"),
            "created_at": _iso(),
            "created_by": actor,
        }
        conn.execute(
            f"INSERT INTO plant_profiles ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
            tuple(values.values()),
        )
        conn.execute(
            """
            INSERT INTO system_settings (key, value_json, updated_at, updated_by)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json,
                updated_at = excluded.updated_at, updated_by = excluded.updated_by
            """,
            (KEY_ACTIVE_PROFILE, json.dumps(pid), _iso(), actor),
        )

        old = _row_to_profile(previous) if previous else None
        changed = (
            sorted(k for k in values if old is None or old.get(k) != values[k]
                   if k not in ("version", "created_at", "created_by"))
        )
        event_log.record_event(
            ET.PROFILE_UPDATED,
            source_component="settings",
            status="created" if previous is None else "updated",
            user_id=actor,
            details={"profile_id": pid, "version": version, "changed_fields": changed,
                     "old": old, "new": values},
            conn=conn,
        )

    return values


def effective_limits(profile: dict[str, Any] | None = None) -> dict[str, int | float] | None:
    """The safety-relevant numbers of the active profile, or ``None``."""
    profile = profile or get_active_profile()
    if not profile:
        return None
    return {
        "sensor_freshness_s": profile["sensor_freshness_s"],
        "max_runtime_s": profile["max_runtime_s"],
        "min_off_s": profile["min_off_s"],
        "daily_cap_s": profile["daily_cap_s"],
        "moisture_start_pct": profile["moisture_start_pct"],
        "moisture_stop_pct": profile["moisture_stop_pct"],
        "manual_assist_start_grace_s": profile["manual_assist_start_grace_s"],
        "manual_assist_stop_grace_s": profile["manual_assist_stop_grace_s"],
    }


def settings_snapshot() -> dict[str, Any]:
    mode = get_mode()
    profile = get_active_profile()
    return {
        "mode": mode["mode"],
        "mode_is_default": mode["is_default"],
        "mode_updated_at": mode["updated_at"],
        "manual_assist_enabled": manual_assist_enabled(),
        "ai": ai_settings_view(),
        "emergency_stop_active": emergency_stop_active(),
        "active_profile": (
            {"profile_id": profile["profile_id"], "version": profile["version"], "name": profile["name"]}
            if profile else None
        ),
    }
