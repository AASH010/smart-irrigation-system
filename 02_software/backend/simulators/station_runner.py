"""Connects a SimulatedStation to a message bus (real broker or in-memory)."""

from __future__ import annotations

import copy
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from services.mqtt_bus import MessageBus
from simulators.esp32_station import SimulatedStation
from simulators.scenarios import Behavior, Scenario

logger = logging.getLogger("simulator")


class StationRunner:
    def __init__(
        self,
        bus: MessageBus,
        scenario: Scenario,
        *,
        telemetry_topic: str,
        pump_topic: str,
        ack_topic: str,
        speedup: float = 1.0,
        clock: Callable[[], float] = time.time,
        api_base: str | None = None,
        api_token: str | None = None,
    ) -> None:
        self.bus = bus
        self.scenario = scenario
        self.station = SimulatedStation(scenario.station)
        self.telemetry_topic = telemetry_topic
        self.pump_topic = pump_topic
        self.ack_topic = ack_topic
        self.speedup = speedup
        self._clock = clock
        self._lock = threading.RLock()
        self._last_now: float | None = None
        self._messages = 0
        self._cycles = 0
        self._disconnected_until_cycle = 0
        self.api_base = api_base.rstrip("/") if api_base else None
        self.api_token = api_token
        self._user_acted: set[str] = set()
        self.published: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ setup
    def start(self) -> None:
        self.bus.connect()
        self.bus.subscribe(self.pump_topic, self._on_command, qos=1)
        logger.info("Simulator started: scenario=%s device=%s", self.scenario.name, self.station.config.device_id)

    def stop(self) -> None:
        self.bus.disconnect()

    # ------------------------------------------------------------------ commands
    def _on_command(self, topic: str, raw: bytes) -> None:
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            logger.warning("Ignoring malformed pump command")
            return

        with self._lock:
            before = self.station.pump_state
            reply = self.station.handle_command(payload, self._clock())
            after = self.station.pump_state

        if before != after:
            logger.info("Pump %s -> %s (command %s)", before, after, payload.get("command_id"))
        if reply is not None:
            self.bus.publish(self.ack_topic, json.dumps(reply), qos=1)
            logger.info("Ack %s for %s", reply["result"], reply["command_id"])

    # ------------------------------------------------------------------ publishing
    def _publish(self, payload: dict[str, Any] | str) -> bool:
        raw = payload if isinstance(payload, str) else json.dumps(payload, allow_nan=False)
        result = self.bus.publish(self.telemetry_topic, raw, qos=1)
        if result.sent and isinstance(payload, dict):
            self.published.append(payload)
        return result.sent

    def publish_once(self, now: float | None = None) -> list[dict[str, Any]]:
        """One publish cycle: advance physics, then publish per the scenario behaviour."""
        now = self._clock() if now is None else now
        behavior: Behavior = self.scenario.behavior
        out: list[dict[str, Any]] = []

        with self._lock:
            self._cycles += 1
            if self._last_now is not None:
                self.station.step((now - self._last_now) * self.speedup)
            self._last_now = now

            if behavior.disconnect_every and self._cycles % behavior.disconnect_every == 0:
                self._disconnected_until_cycle = self._cycles + behavior.disconnect_cycles
                self.bus.disconnect()
                logger.warning("Simulated MQTT disconnect")
            if self._disconnected_until_cycle and self._cycles >= self._disconnected_until_cycle:
                self._disconnected_until_cycle = 0
                self.bus.connect()
                logger.warning("Simulated MQTT reconnect")

            if behavior.stale_after_messages is not None and self._messages >= behavior.stale_after_messages:
                return out

            count = behavior.burst or 1
            for _ in range(count):
                reading = self.station.telemetry(now)
                self._messages += 1
                out.extend(self._apply_behavior(reading, behavior))

        if self.api_base and behavior.user_behavior:
            self._play_user(behavior.user_behavior)
        return out

    def _apply_behavior(self, reading: dict[str, Any], behavior: Behavior) -> list[dict[str, Any]]:
        published: list[dict[str, Any]] = []
        n = self._messages
        candidate = copy.deepcopy(reading)

        if behavior.invalid_every and n % behavior.invalid_every == 0:
            candidate["sensors"]["soil_moisture_pct"] = 150.0          # impossible value
        elif behavior.missing_field_every and n % behavior.missing_field_every == 0:
            candidate["sensors"].pop("soil_moisture_pct")               # required field missing

        if self._publish(candidate):
            published.append(candidate)

        if behavior.duplicate and self._publish(candidate):
            published.append(candidate)

        if behavior.conflict:
            different = copy.deepcopy(reading)
            different["sensors"]["soil_moisture_pct"] = round(
                min(100.0, different["sensors"]["soil_moisture_pct"] + 7.5), 2)
            if self._publish(different):
                published.append(different)

        return published

    # ------------------------------------------------------------------ scripted user
    def _api(self, method: str, path: str, body: dict | None = None) -> Any:
        request = urllib.request.Request(
            self.api_base + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {self.api_token}"} if self.api_token else {})},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode())

    def _play_user(self, behavior: str) -> None:
        wanted = {"respond_on": "WATERING_REQUIRED", "respond_off": "STOP_WATERING"}[behavior]
        try:
            alerts = self._api("GET", "/api/alerts?status=active")
            for alert in alerts.get("alerts", []):
                if alert["type"] == wanted and alert["alert_id"] not in self._user_acted:
                    self._user_acted.add(alert["alert_id"])
                    self._api("POST", f"/api/alerts/{alert['alert_id']}/action",
                              {"action": "pump_on" if behavior == "respond_on" else "pump_off"})
                    logger.info("Simulated user responded to %s", alert["alert_id"])
        except (urllib.error.URLError, OSError, ValueError) as exc:
            logger.warning("Simulated user could not reach the API: %s", exc)

    # ------------------------------------------------------------------ loop
    def run_forever(self, interval_s: float, stop: threading.Event, max_cycles: int | None = None) -> None:
        cycles = 0
        while not stop.is_set():
            self.publish_once()
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            stop.wait(interval_s)
