"""Shared helpers for control-plane tests (not a test module)."""

from __future__ import annotations

from services import device_state, settings_service
from services.mqtt_bus import PublishResult

# TEST-ONLY numbers. They are not agronomic recommendations.
TEST_PROFILE = {
    "name": "Test bed",
    "plant_type": "test-plant",
    "moisture_start_pct": 35.0,
    "moisture_stop_pct": 60.0,
    "sensor_freshness_s": 60,
    "max_runtime_s": 120,
    "min_off_s": 30,
    "manual_assist_start_grace_s": 60,
    "manual_assist_stop_grace_s": 30,
    "daily_cap_s": 600,
}

DEVICE = "esp32_station_01"


class FakeClock:
    def __init__(self, start: float = 1_790_000_000.0) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


class RecordingActuator:
    """Stands in for MqttActuator; records payloads, can fail on demand."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.fail = False
        self.unconfirmed = False

    def send(self, payload: dict) -> PublishResult:
        if self.fail:
            return PublishResult(False, False, "injected failure")
        self.sent.append(dict(payload))
        return PublishResult(True, not self.unconfirmed, "not confirmed" if self.unconfirmed else None)


def seed_profile(**overrides) -> dict:
    return settings_service.save_profile({**TEST_PROFILE, **overrides}, actor="test")


def snapshot(clock, moisture: float = 30.0, pump: bool = False, device: str = DEVICE,
             ts: float | None = None, **kw) -> device_state.TelemetrySnapshot:
    stamp = int(ts if ts is not None else clock.now)
    return device_state.TelemetrySnapshot(
        device_id=device, timestamp=stamp, moisture=moisture, temperature=kw.get("temperature", 25.0),
        ph=kw.get("ph", 6.8), ec=kw.get("ec", 1200.0), nitrogen=kw.get("nitrogen"), phosphorus=kw.get("phosphorus"),
        potassium=kw.get("potassium"), pump_state=pump, received_ts=float(stamp),
    )


def feed(clock, moisture: float = 30.0, pump: bool = False, device: str = DEVICE) -> device_state.TelemetrySnapshot:
    snap = snapshot(clock, moisture, pump, device)
    device_state.upsert(snap)
    return snap
