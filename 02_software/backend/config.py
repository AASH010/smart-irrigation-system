"""Central, environment-driven configuration for the AeroSoil backend.

Every component (subscriber, simulators, health checks, actuator adapter,
control plane) reads MQTT and runtime settings through this module so the
variable names and defaults are identical everywhere.

Values are read lazily (each call re-reads the environment) so tests and
operators can change them without re-importing modules.

Legacy variable names remain supported as fallbacks:
    MQTT_BROKER      <- MQTT_BROKER_HOST
    MQTT_PORT        <- MQTT_BROKER_PORT
    MQTT_TOPIC       -> MQTT_TELEMETRY_TOPIC (``MQTT_TELEMETRY_TOPIC`` wins)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
REPO_ROOT = BACKEND_DIR.parents[1]

DEFAULT_TELEMETRY_TOPIC = "smart-irrigation/telemetry"
DEFAULT_PUMP_TOPIC = "smart-irrigation/actuators/pump"
DEFAULT_PUMP_ACK_TOPIC = "smart-irrigation/actuators/pump/ack"

# Public brokers are fine for local experiments only. Use an authenticated,
# access-controlled broker for anything private (see README).
DEFAULT_BROKER = "localhost"


def env_str(*names: str, default: str | None = None) -> str | None:
    """Return the first non-empty environment variable among ``names``."""
    for name in names:
        value = os.getenv(name)
        if value is not None and value.strip() != "":
            return value.strip()
    return default


def env_int(*names: str, default: int) -> int:
    value = env_str(*names)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"{names[0]} must be an integer, got {value!r}.") from exc


def env_float(*names: str, default: float) -> float:
    value = env_str(*names)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise ValueError(f"{names[0]} must be a number, got {value!r}.") from exc


def env_bool(*names: str, default: bool = False) -> bool:
    value = env_str(*names)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class MqttConfig:
    host: str
    port: int
    username: str | None
    password: str | None
    timeout: float
    telemetry_topic: str
    pump_topic: str
    pump_ack_topic: str


def mqtt_config() -> MqttConfig:
    return MqttConfig(
        host=env_str("MQTT_BROKER", "MQTT_BROKER_HOST", default=DEFAULT_BROKER),
        port=env_int("MQTT_PORT", "MQTT_BROKER_PORT", default=1883),
        username=env_str("MQTT_USERNAME"),
        password=os.getenv("MQTT_PASSWORD") or None,
        timeout=env_float("MQTT_TIMEOUT", default=10.0),
        telemetry_topic=env_str(
            "MQTT_TELEMETRY_TOPIC", "MQTT_TOPIC", default=DEFAULT_TELEMETRY_TOPIC
        ),
        pump_topic=env_str("MQTT_PUMP_TOPIC", default=DEFAULT_PUMP_TOPIC),
        pump_ack_topic=env_str("MQTT_PUMP_ACK_TOPIC", default=DEFAULT_PUMP_ACK_TOPIC),
    )


def app_database_path() -> Path:
    """Location of the application database (settings, commands, events...).

    It deliberately lives OUTSIDE ``storage/databases`` because the telemetry
    database manager treats every ``*.db`` file in that folder as a possible
    telemetry database.
    """
    value = env_str("APP_DATABASE_PATH")
    if value:
        return Path(value).expanduser()
    return BACKEND_DIR / "storage" / "app" / "aerosoil_app.db"


def events_fallback_dir() -> Path:
    value = env_str("EVENT_FALLBACK_DIR")
    if value:
        return Path(value).expanduser()
    return BACKEND_DIR / "storage" / "app" / "event_fallback"


def reprocessed_dir() -> Path:
    value = env_str("REPROCESSED_DIR")
    if value:
        return Path(value).expanduser()
    return BACKEND_DIR / "storage" / "reprocessed"


def ai_source_dir() -> Path:
    value = env_str("AI_SRC_DIR")
    if value:
        return Path(value).expanduser()
    return REPO_ROOT / "03_ai" / "src"


def ai_models_dir() -> Path:
    value = env_str("AI_MODELS_DIR")
    if value:
        return Path(value).expanduser()
    return REPO_ROOT / "03_ai" / "models"


def runtime_role() -> str:
    """``full`` | ``api`` | ``disabled`` (see services/runtime.py)."""
    role = (env_str("AEROSOIL_RUNTIME", default="full") or "full").lower()
    if role not in {"full", "api", "disabled"}:
        raise ValueError("AEROSOIL_RUNTIME must be one of: full, api, disabled.")
    return role


def cors_origins() -> list[str]:
    raw = env_str("CORS_ALLOWED_ORIGINS", default="*") or "*"
    return [item.strip() for item in raw.split(",") if item.strip()]


def api_auth_token() -> str | None:
    return env_str("API_AUTH_TOKEN")
