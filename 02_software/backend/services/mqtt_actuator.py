"""The single MQTT actuator adapter.

Only the PumpController calls :meth:`MqttActuator.send`. Nothing else in the
backend (API routes, AI, schedulers) publishes pump commands.

Command message (topic ``MQTT_PUMP_TOPIC``)::

    {"schema": 1, "command_id": "...", "device_id": "...", "pump_state": true,
     "issued_at": 1790000000, "expires_at": 1790000030, "source": "AUTO"}

``pump_state`` keeps the key used by the original test tools. Acknowledgement
(topic ``MQTT_PUMP_ACK_TOPIC``)::

    {"command_id": "...", "device_id": "...", "result": "accepted"|"rejected",
     "reason": null, "reported_state": true, "timestamp": 1790000001}
"""

from __future__ import annotations

import json
import logging
import time
from typing import Callable

from services.mqtt_bus import MessageBus, PublishResult

logger = logging.getLogger(__name__)

COMMAND_SCHEMA_VERSION = 1


class MqttActuator:
    def __init__(self, bus: MessageBus, command_topic: str, ack_topic: str) -> None:
        self._bus = bus
        self.command_topic = command_topic
        self.ack_topic = ack_topic

    def send(self, command: dict) -> PublishResult:
        payload = {"schema": COMMAND_SCHEMA_VERSION, **command, "sent_at_ms": int(time.time() * 1000)}
        return self._bus.publish(
            self.command_topic,
            json.dumps(payload, separators=(",", ":"), allow_nan=False),
            qos=1,
            wait=True,
        )

    def listen_for_acks(self, handler: Callable[[dict], None]) -> None:
        def _on_message(topic: str, raw: bytes) -> None:
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                logger.warning("Ignoring malformed pump acknowledgement on %s", topic)
                return
            if isinstance(data, dict):
                handler(data)

        self._bus.subscribe(self.ack_topic, _on_message, qos=1)

    def is_connected(self) -> bool:
        return self._bus.is_connected()
