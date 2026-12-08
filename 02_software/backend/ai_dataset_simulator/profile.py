"""Internal plant profile used ONLY by the dataset generator (plan section 3.1).

It mirrors the field structure and the validation rules of the backend profile
(``services.settings_service``) so experiments use realistic, valid profiles,
but it is a separate object: it never reads or writes the backend database and
never changes the real user's profile.

The numeric values the generator puts in here are SIMULATOR EXPERIMENT VALUES,
not agronomic recommendations for any real plant.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace
from typing import Any

MAX_TIMER_S = 86_400
PROFILE_SOURCES = ("default", "user", "ai_suggested")  # same vocabulary as the backend
ORIGIN = "ai_dataset_simulator"

_TEXT_FIELDS = ("plant_type", "growth_stage", "soil_type", "growing_context", "notes")
_REQUIRED_TIMER_FIELDS = (
    "sensor_freshness_s",
    "max_runtime_s",
    "min_off_s",
    "manual_assist_start_grace_s",
    "manual_assist_stop_grace_s",
)
_TIMER_MIN = {"sensor_freshness_s": 5}

# Fields the backend accepts (services.settings_service.PROFILE_INPUT_FIELDS + source/profile_id).
BACKEND_FIELDS = (
    "name", *_TEXT_FIELDS, "moisture_start_pct", "moisture_stop_pct", *_REQUIRED_TIMER_FIELDS,
    "daily_cap_s", "source", "profile_id",
)


class ProfileValidationError(ValueError):
    def __init__(self, errors: list[dict[str, str]]) -> None:
        self.errors = errors
        super().__init__("; ".join(f"{e['field']}: {e['message']}" for e in errors))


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


def validate_profile_dict(data: Any) -> list[dict[str, str]]:
    """Same rules as the backend ``validate_profile`` (parity is covered by a test)."""
    errors: list[dict[str, str]] = []

    def err(field: str, message: str) -> None:
        errors.append({"field": field, "message": message})

    if not isinstance(data, dict):
        return [{"field": "profile", "message": "must be an object"}]

    for field in sorted(set(data) - set(BACKEND_FIELDS)):
        err(field, "unknown field")

    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        err("name", "required text, 1-80 characters")

    for field in _TEXT_FIELDS:
        value = data.get(field)
        if value is not None and (not isinstance(value, str) or len(value) > 500):
            err(field, "must be text of at most 500 characters")

    for field in ("moisture_start_pct", "moisture_stop_pct"):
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


@dataclass(frozen=True)
class InternalPlantProfile:
    """One experiment profile. Immutable: change it with :meth:`derive` (new version)."""

    profile_id: str
    version: int
    name: str
    moisture_start_pct: float
    moisture_stop_pct: float
    sensor_freshness_s: int
    max_runtime_s: int
    min_off_s: int
    manual_assist_start_grace_s: int
    manual_assist_stop_grace_s: int
    daily_cap_s: int | None = None
    plant_type: str | None = None
    growth_stage: str | None = None
    soil_type: str | None = None
    growing_context: str | None = None
    notes: str | None = "Simulation-only experiment profile; not an agronomic recommendation."
    source: str = "default"
    origin: str = ORIGIN  # generator-only marker, not a backend field

    def backend_view(self) -> dict[str, Any]:
        """The subset the backend profile contract knows (what ``validate_profile_dict`` checks)."""
        data = asdict(self)
        return {key: data[key] for key in BACKEND_FIELDS}

    def errors(self) -> list[dict[str, str]]:
        return validate_profile_dict(self.backend_view())

    def validate(self) -> "InternalPlantProfile":
        problems = self.errors()
        if problems:
            raise ProfileValidationError(problems)
        return self

    def derive(self, **changes: Any) -> "InternalPlantProfile":
        """A new, validated version of this profile (version + 1) with ``changes`` applied."""
        return replace(self, version=self.version + 1, **changes).validate()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
