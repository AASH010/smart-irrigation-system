"""MQTT transport boundary.

Everything that talks MQTT in the control plane (actuator adapter, ack
listener, full simulator) goes through :class:`MessageBus`. Two
implementations exist:

* :class:`PahoBus`    - the real broker client (paho-mqtt, imported lazily).
* :class:`InMemoryBroker` / :class:`InMemoryClient` - an isolated, local
  broker used by automated tests and by the offline simulator, so tests
  never depend on a public broker. It dispatches on a worker thread, like
  a real network client, so re-entrancy behaves realistically.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable

from config import MqttConfig, mqtt_config

logger = logging.getLogger(__name__)

MessageCallback = Callable[[str, bytes], None]
StateCallback = Callable[[bool, str | None], None]


@dataclass(frozen=True)
class PublishResult:
    """Outcome of a publish.

    ``sent``       False means the message definitely did NOT leave this process.
    ``confirmed``  True means the broker acknowledged it (QoS 1 PUBACK).
    A sent-but-unconfirmed message may still arrive: callers must treat it
    as "published, outcome unknown".
    """

    sent: bool
    confirmed: bool
    error: str | None = None


def topic_matches(topic_filter: str, topic: str) -> bool:
    """MQTT topic filter matching with ``+`` and ``#`` wildcards."""
    filter_parts = topic_filter.split("/")
    topic_parts = topic.split("/")

    for index, part in enumerate(filter_parts):
        if part == "#":
            return True
        if index >= len(topic_parts):
            return False
        if part != "+" and part != topic_parts[index]:
            return False

    return len(filter_parts) == len(topic_parts)


class MessageBus(ABC):
    @abstractmethod
    def connect(self) -> None: ...

    @abstractmethod
    def disconnect(self) -> None: ...

    @abstractmethod
    def is_connected(self) -> bool: ...

    @abstractmethod
    def publish(
        self,
        topic: str,
        payload: bytes | str,
        qos: int = 1,
        retain: bool = False,
        wait: bool = True,
    ) -> PublishResult: ...

    @abstractmethod
    def subscribe(self, topic_filter: str, callback: MessageCallback, qos: int = 1) -> None: ...

    def set_state_callback(self, callback: StateCallback | None) -> None:  # optional
        self._state_callback = callback


def _to_bytes(payload: bytes | str) -> bytes:
    return payload if isinstance(payload, bytes) else payload.encode("utf-8")


# --------------------------------------------------------------------------- #
# Real broker
# --------------------------------------------------------------------------- #


class PahoBus(MessageBus):
    """paho-mqtt client with automatic reconnect and re-subscription."""

    def __init__(self, config: MqttConfig | None = None, client_id: str = "aerosoil-bus") -> None:
        self._config = config or mqtt_config()
        self._client_id = client_id
        self._client = None
        self._subscriptions: list[tuple[str, MessageCallback, int]] = []
        self._lock = threading.RLock()
        self._connected = threading.Event()
        self._state_callback: StateCallback | None = None

    # -- lifecycle ---------------------------------------------------------- #
    def connect(self) -> None:
        import paho.mqtt.client as mqtt  # lazy: tests never need paho

        with self._lock:
            if self._client is not None:
                return

            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=self._client_id,
                protocol=mqtt.MQTTv311,
            )

            if self._config.username:
                client.username_pw_set(self._config.username, self._config.password)

            client.on_connect = self._on_connect
            client.on_disconnect = self._on_disconnect
            client.on_message = self._on_message
            client.reconnect_delay_set(min_delay=1, max_delay=30)
            self._client = client

        # connect_async + loop_start: an unreachable broker must not crash
        # the process; paho keeps retrying in the background.
        client.connect_async(self._config.host, self._config.port, keepalive=60)
        client.loop_start()

    def disconnect(self) -> None:
        with self._lock:
            client, self._client = self._client, None
        if client is None:
            return
        try:
            client.disconnect()
        finally:
            client.loop_stop()
            self._connected.clear()

    def is_connected(self) -> bool:
        return self._connected.is_set()

    def wait_connected(self, timeout: float) -> bool:
        return self._connected.wait(timeout)

    # -- paho callbacks ------------------------------------------------------ #
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        failed = getattr(reason_code, "is_failure", reason_code != 0)
        if failed:
            logger.error("MQTT connection failed: %s", reason_code)
            self._notify(False, f"connect failed: {reason_code}")
            return

        self._connected.set()
        with self._lock:
            subscriptions = list(self._subscriptions)
        for topic_filter, _, qos in subscriptions:
            client.subscribe(topic_filter, qos=qos)
        logger.info("MQTT connected to %s:%s", self._config.host, self._config.port)
        self._notify(True, None)

    def _on_disconnect(self, client, userdata, disconnect_flags=None, reason_code=None, properties=None):
        self._connected.clear()
        logger.warning("MQTT disconnected: %s", reason_code)
        self._notify(False, str(reason_code))

    def _on_message(self, client, userdata, message):
        with self._lock:
            subscriptions = list(self._subscriptions)
        for topic_filter, callback, _ in subscriptions:
            if topic_matches(topic_filter, message.topic):
                try:
                    callback(message.topic, bytes(message.payload))
                except Exception:  # noqa: BLE001 - never kill the network thread
                    logger.exception("MQTT callback failed for %s", message.topic)

    def _notify(self, connected: bool, error: str | None) -> None:
        callback = getattr(self, "_state_callback", None)
        if callback:
            try:
                callback(connected, error)
            except Exception:  # noqa: BLE001
                logger.exception("MQTT state callback failed")

    # -- operations ----------------------------------------------------------- #
    def subscribe(self, topic_filter: str, callback: MessageCallback, qos: int = 1) -> None:
        with self._lock:
            self._subscriptions.append((topic_filter, callback, qos))
            client = self._client
        if client is not None and self.is_connected():
            client.subscribe(topic_filter, qos=qos)

    def publish(self, topic, payload, qos=1, retain=False, wait=True) -> PublishResult:
        import paho.mqtt.client as mqtt

        with self._lock:
            client = self._client

        if client is None or not self.is_connected():
            return PublishResult(False, False, "MQTT client is not connected")

        try:
            info = client.publish(topic, _to_bytes(payload), qos=qos, retain=retain)
        except (ValueError, RuntimeError, OSError) as exc:
            return PublishResult(False, False, f"{type(exc).__name__}: {exc}")

        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            return PublishResult(False, False, f"publish rc={info.rc}")

        if not wait:
            return PublishResult(True, False, None)

        try:
            info.wait_for_publish(timeout=self._config.timeout)
        except (ValueError, RuntimeError) as exc:
            return PublishResult(True, False, f"{type(exc).__name__}: {exc}")

        if info.is_published():
            return PublishResult(True, True, None)
        return PublishResult(True, False, "publish not confirmed in time")


# --------------------------------------------------------------------------- #
# Isolated in-memory broker (tests / offline simulation)
# --------------------------------------------------------------------------- #


class InMemoryBroker:
    """A tiny local broker with one dispatch thread (asynchronous, ordered)."""

    def __init__(self) -> None:
        self._queue: queue.Queue = queue.Queue()
        self._clients: list[InMemoryClient] = []
        self._lock = threading.RLock()
        self._idle = threading.Condition()
        self._in_flight = 0
        self._stop = threading.Event()
        self.published: list[tuple[str, bytes]] = []
        self.callback_errors: list[BaseException] = []
        self._thread = threading.Thread(target=self._run, name="in-memory-broker", daemon=True)
        self._thread.start()

    def client(self, name: str = "client") -> "InMemoryClient":
        endpoint = InMemoryClient(self, name)
        with self._lock:
            self._clients.append(endpoint)
        return endpoint

    def _enqueue(self, topic: str, payload: bytes) -> None:
        with self._idle:
            self._in_flight += 1
        self.published.append((topic, payload))
        self._queue.put((topic, payload))

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                topic, payload = self._queue.get(timeout=0.05)
            except queue.Empty:
                continue

            try:
                with self._lock:
                    clients = list(self._clients)
                for endpoint in clients:
                    endpoint._deliver(topic, payload)
            finally:
                with self._idle:
                    self._in_flight -= 1
                    self._idle.notify_all()

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """Block until every queued message (and cascades) has been handled."""
        deadline = time.monotonic() + timeout
        with self._idle:
            while self._in_flight > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._idle.wait(remaining)
        return True

    def messages_on(self, topic: str) -> list[bytes]:
        return [payload for t, payload in self.published if t == topic]

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)


class InMemoryClient(MessageBus):
    def __init__(self, broker: InMemoryBroker, name: str) -> None:
        self._broker = broker
        self.name = name
        self._connected = False
        self._subs: list[tuple[str, MessageCallback]] = []
        self._fail_publishes = 0
        self._unconfirmed_publishes = 0
        self._state_callback: StateCallback | None = None

    # -- lifecycle -------------------------------------------------------------- #
    def connect(self) -> None:
        self._connected = True
        self._notify(True, None)

    def disconnect(self) -> None:
        was = self._connected
        self._connected = False
        if was:
            self._notify(False, "disconnected")

    def is_connected(self) -> bool:
        return self._connected

    def _notify(self, connected: bool, error: str | None) -> None:
        if self._state_callback:
            self._state_callback(connected, error)

    # -- fault injection ---------------------------------------------------------- #
    def fail_next_publishes(self, count: int = 1) -> None:
        """The next ``count`` publishes report ``sent=False`` (never delivered)."""
        self._fail_publishes = count

    def drop_next_publishes_unconfirmed(self, count: int = 1) -> None:
        """The next ``count`` publishes are delivered but reported unconfirmed."""
        self._unconfirmed_publishes = count

    # -- operations ----------------------------------------------------------------- #
    def subscribe(self, topic_filter: str, callback: MessageCallback, qos: int = 1) -> None:
        self._subs.append((topic_filter, callback))

    def publish(self, topic, payload, qos=1, retain=False, wait=True) -> PublishResult:
        if not self._connected:
            return PublishResult(False, False, "MQTT client is not connected")

        if self._fail_publishes > 0:
            self._fail_publishes -= 1
            return PublishResult(False, False, "injected publish failure")

        self._broker._enqueue(topic, _to_bytes(payload))

        if self._unconfirmed_publishes > 0:
            self._unconfirmed_publishes -= 1
            return PublishResult(True, False, "injected: publish not confirmed")

        return PublishResult(True, True, None)

    def _deliver(self, topic: str, payload: bytes) -> None:
        if not self._connected:
            return
        for topic_filter, callback in list(self._subs):
            if topic_matches(topic_filter, topic):
                try:
                    callback(topic, payload)
                except BaseException as exc:  # noqa: BLE001
                    self._broker.callback_errors.append(exc)


class NullBus(MessageBus):
    """Used when MQTT is disabled: every publish fails visibly."""

    def connect(self) -> None:
        return None

    def disconnect(self) -> None:
        return None

    def is_connected(self) -> bool:
        return False

    def publish(self, topic, payload, qos=1, retain=False, wait=True) -> PublishResult:
        return PublishResult(False, False, "MQTT is disabled (AEROSOIL_RUNTIME=disabled)")

    def subscribe(self, topic_filter, callback, qos=1) -> None:
        return None
