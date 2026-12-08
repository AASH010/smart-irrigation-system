"""Stateful simulation of one ESP32 station (sensors + pump).

Pure logic: no MQTT, no wall-clock sleeping. The runner (station_runner.py)
connects it to a message bus. This replaces physical hardware during
development; success here is NOT proof of physical pump safety or sensor
accuracy (see the hardware-validation milestone).

Simplified, documented simulation rules (parameters, not agronomy):

* pump OFF  moisture falls by ``evaporation_pct_per_min`` per minute, a bit
            faster when warmer than 25 degC;
* pump ON   moisture rises by ``watering_gain_pct_per_min`` per minute,
            slowing as the soil approaches saturation (x (1 - moisture/100));
* small Gaussian sensor noise, values clamped to 0-100.
"""

from __future__ import annotations

import math
import random
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from typing import Any


@dataclass
class StationConfig:
    device_id: str = "esp32_station_01"
    seed: int | None = 1234
    initial_moisture: float = 45.0
    temperature_c: float = 26.0
    ph: float = 6.8
    ec_us_cm: float | None = 1200.0  # uS/cm; None -> null in telemetry
    npk: tuple[float, float, float] | None = (40.0, 20.0, 30.0)  # None -> null in telemetry
    evaporation_pct_per_min: float = 0.5
    watering_gain_pct_per_min: float = 4.0
    noise_pct: float = 0.05
    initial_pump_state: bool = False
    # fault injection (for safety / honesty tests)
    pump_stuck: bool = False        # accepts commands, but the pump never changes state
    drop_acks: bool = False         # applies commands but never acknowledges them
    ack_without_report: bool = False
    command_cache_size: int = 64


class SimulatedStation:
    def __init__(self, config: StationConfig | None = None) -> None:
        self.config = config or StationConfig()
        self._rng = random.Random(self.config.seed)
        self.moisture = float(self.config.initial_moisture)
        self.pump_state = bool(self.config.initial_pump_state)
        self._last_ts = 0
        self._seen: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
        self.commands_received = 0
        self.state_changes: list[tuple[float, bool, str]] = []

    # ------------------------------------------------------------------ physics
    def step(self, dt_s: float) -> None:
        """Advance the simulated soil by ``dt_s`` simulated seconds."""
        if dt_s <= 0:
            return
        minutes = dt_s / 60.0
        if self.pump_state:
            gain = self.config.watering_gain_pct_per_min * (1.0 - self.moisture / 100.0)
            self.moisture += gain * minutes
        else:
            warm = 1.0 + max(0.0, self.config.temperature_c - 25.0) / 50.0
            self.moisture -= self.config.evaporation_pct_per_min * warm * minutes
        if self.config.noise_pct:
            self.moisture += self._rng.gauss(0.0, self.config.noise_pct)
        self.moisture = min(100.0, max(0.0, self.moisture))

    # ------------------------------------------------------------------ telemetry
    def telemetry(self, now: float) -> dict[str, Any]:
        """Canonical v2 payload (schemas/telemetry.schema.json). Timestamps are unique and increasing."""
        timestamp = int(now)
        if timestamp <= self._last_ts:
            timestamp = self._last_ts + 1
        self._last_ts = timestamp

        npk = self.config.npk
        ec = self.config.ec_us_cm
        return {
            "schema_version": 2,
            "device_id": self.config.device_id,
            "timestamp": timestamp,
            "sensors": {
                "soil_moisture_pct": round(self.moisture, 2),
                "soil_temperature_c": round(self.config.temperature_c, 2),
                "soil_ec_us_cm": None if ec is None else round(ec, 1),
                "soil_ph": round(self.config.ph, 2),
                "nitrogen_mg_kg": None if npk is None else npk[0],
                "phosphorus_mg_kg": None if npk is None else npk[1],
                "potassium_mg_kg": None if npk is None else npk[2],
            },
            "actuators": {"pump_state": self.pump_state},
        }

    # ------------------------------------------------------------------ commands
    def handle_command(self, payload: Any, now: float) -> dict[str, Any] | None:
        """Process a pump command; return the acknowledgement to publish (or None)."""
        if not isinstance(payload, dict):
            return None

        command_id = payload.get("command_id")
        if not isinstance(command_id, str) or not command_id:
            return None

        target = payload.get("device_id")
        if target is not None and target != self.config.device_id:
            return None  # addressed to another station

        if command_id in self._seen:  # duplicate delivery: answer identically, act once
            return self._seen[command_id]

        self.commands_received += 1

        def ack(result: str, reason: str | None = None) -> dict[str, Any]:
            return {
                "command_id": command_id,
                "device_id": self.config.device_id,
                "result": result,
                "reason": reason,
                "reported_state": None if self.config.ack_without_report else self.pump_state,
                "timestamp": int(now),
                "operating_mode": "SIMULATION",   # this station is a software simulation, like the firmware default
                "processing_ms": 0,
            }

        desired = payload.get("pump_state")
        expires_at = payload.get("expires_at")

        if not isinstance(desired, bool):
            reply = ack("rejected", "invalid_pump_state")
        elif isinstance(expires_at, (int, float)) and not isinstance(expires_at, bool) and expires_at < now:
            reply = ack("rejected", "expired")
        else:
            if not self.config.pump_stuck and desired != self.pump_state:
                self.pump_state = desired
                self.state_changes.append((now, desired, str(payload.get("source"))))
            reply = ack("accepted")

        self._remember(command_id, reply)
        return None if (self.config.drop_acks and reply["result"] == "accepted") else reply

    def _remember(self, command_id: str, reply: dict[str, Any]) -> None:
        self._seen[command_id] = reply
        while len(self._seen) > self.config.command_cache_size:
            self._seen.popitem(last=False)


def with_overrides(config: StationConfig, **changes: Any) -> StationConfig:
    return replace(config, **changes)


def is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
