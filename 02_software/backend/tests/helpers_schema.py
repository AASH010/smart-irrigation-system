"""JSON Schema validation for tests.

Uses the real ``jsonschema`` library when it is installed. Otherwise falls back to
a minimal validator that understands only the keywords schemas/telemetry.schema.json
uses (type incl. unions, const, minimum, maximum, minLength, required, properties,
additionalProperties). The fallback exists so the schema tests run everywhere.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
SCHEMA_PATH = BACKEND / "schemas" / "telemetry.schema.json"


def load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _type_ok(name: str, value: Any) -> bool:
    return {
        "object": isinstance(value, dict),
        "string": isinstance(value, str),
        "boolean": isinstance(value, bool),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "null": value is None,
    }[name]


def _fallback_errors(schema: dict, value: Any, path: str = "$") -> list[str]:
    if "const" in schema and value != schema["const"]:
        return [f"{path}: must equal {schema['const']!r}"]

    declared = schema.get("type")
    if declared is not None:
        names = declared if isinstance(declared, list) else [declared]
        if not any(_type_ok(name, value) for name in names):
            return [f"{path}: wrong type"]

    if value is None:
        return []

    errors: list[str] = []
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above {schema['maximum']}")
    if isinstance(value, str) and len(value) < schema.get("minLength", 0):
        errors.append(f"{path}: too short")
    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{path}.{name}: missing")
        properties = schema.get("properties", {})
        for key, item in value.items():
            if key in properties:
                errors += _fallback_errors(properties[key], item, f"{path}.{key}")
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}.{key}: not allowed")
    return errors


def schema_errors(instance: Any) -> list[str]:
    schema = load_schema()
    try:
        import jsonschema
    except ImportError:
        return _fallback_errors(schema, instance)
    validator = jsonschema.Draft202012Validator(schema)
    return [f"{'.'.join(map(str, e.absolute_path)) or '$'}: {e.message}" for e in validator.iter_errors(instance)]


def valid_message() -> dict[str, Any]:
    return {
        "schema_version": 2, "device_id": "esp32_station_01", "timestamp": 1_790_000_000,
        "sensors": {"soil_moisture_pct": 45.5, "soil_temperature_c": 24.5, "soil_ec_us_cm": 1200,
                    "soil_ph": 6.8, "nitrogen_mg_kg": 40, "phosphorus_mg_kg": 20, "potassium_mg_kg": 30},
        "actuators": {"pump_state": False},
    }
