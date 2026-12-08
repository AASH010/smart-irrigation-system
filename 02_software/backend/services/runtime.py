"""Control-plane runtime: wiring, process leases and background threads.

Roles (``AEROSOIL_RUNTIME``)
    full      ingestion + control: pump controller, acknowledgement listener,
              AUTO/MANUAL engine and watchdog. This is the single "owner".
    api       read/command only: the API can publish pump commands through its
              controller; acknowledgements and the watchdog belong to the
              process that holds the control lease.
    disabled  no MQTT at all (tests, offline docs). Pump commands fail visibly.

Duplicate protection: two named leases in the application database
(``ingestion`` and ``control``) with a heartbeat. A second process asking for
a lease that a live process holds is refused instead of silently double-ingesting
or double-controlling.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from config import env_bool, env_float, env_int, env_str, mqtt_config, runtime_role
from database.app_database import get_app_connection, transaction
from services import event_log, heartbeat
from services import event_types as ET
from services.ai_service import AiService
from services.alert_service import AlertService
from services.decision_engine import DecisionEngine
from services.device_state import TelemetrySnapshot
from services.mode_manager import ModeManager
from services.mqtt_actuator import MqttActuator
from services.mqtt_bus import MessageBus, NullBus, PahoBus
from services.pump_controller import ControllerConfig, PumpController

logger = logging.getLogger(__name__)

LEASE_TTL_S = 45.0
INSTANCE_ID = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"


# --------------------------------------------------------------------------- #
# Leases
# --------------------------------------------------------------------------- #


class Lease:
    def __init__(self, name: str, *, ttl_s: float = LEASE_TTL_S, instance_id: str | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.name = name
        self.ttl_s = ttl_s
        self.instance_id = instance_id or INSTANCE_ID
        self._clock = clock

    def acquire(self) -> bool:
        now = self._clock()
        with transaction() as conn:
            row = conn.execute("SELECT * FROM runtime_lease WHERE name = ?", (self.name,)).fetchone()
            if row is not None and row["instance_id"] != self.instance_id \
                    and now - row["heartbeat_ts"] <= self.ttl_s:
                return False
            conn.execute(
                "INSERT INTO runtime_lease (name, instance_id, pid, heartbeat_ts) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET instance_id = excluded.instance_id, pid = excluded.pid, "
                "heartbeat_ts = excluded.heartbeat_ts",
                (self.name, self.instance_id, os.getpid(), now),
            )
        return True

    def renew(self) -> bool:
        return self.acquire()

    def release(self) -> None:
        try:
            with transaction() as conn:
                conn.execute("DELETE FROM runtime_lease WHERE name = ? AND instance_id = ?",
                             (self.name, self.instance_id))
        except Exception:  # noqa: BLE001
            pass

    def holder(self) -> dict[str, Any] | None:
        return lease_holder(self.name, self.ttl_s, self._clock())


def lease_holder(name: str, ttl_s: float = LEASE_TTL_S, now: float | None = None) -> dict[str, Any] | None:
    """Who holds ``name`` right now (None when free or expired)."""
    now = now if now is not None else time.time()
    conn = get_app_connection()
    try:
        row = conn.execute("SELECT * FROM runtime_lease WHERE name = ?", (name,)).fetchone()
    finally:
        conn.close()
    if row is None or now - row["heartbeat_ts"] > ttl_s:
        return None
    return {"name": name, "instance_id": row["instance_id"], "pid": row["pid"],
            "age_s": round(now - row["heartbeat_ts"], 1)}


# --------------------------------------------------------------------------- #
# Telemetry dispatcher (keeps AI inference off the MQTT network thread)
# --------------------------------------------------------------------------- #


class TelemetryDispatcher:
    def __init__(self, engine: DecisionEngine) -> None:
        self._engine = engine
        self._queue: "queue.Queue[TelemetrySnapshot | None]" = queue.Queue(maxsize=1000)
        self._thread: threading.Thread | None = None
        self.dropped = 0

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="telemetry-dispatcher", daemon=True)
            self._thread.start()

    def submit(self, data: dict[str, Any], received_ts: float | None = None) -> None:
        try:
            snapshot = TelemetrySnapshot.from_dict(data, received_ts)
            self._queue.put_nowait(snapshot)
        except queue.Full:
            self.dropped += 1
            event_log.record_event(ET.WORKER_FAILED, severity="error", source_component="dispatcher",
                                   reason="control queue full; reading skipped for control")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Bad telemetry for control: %s", exc)

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                self._engine.on_telemetry(item)
            finally:
                self._queue.task_done()

    def drain(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks:
            if time.monotonic() > deadline:
                return False
            time.sleep(0.01)
        return True

    def stop(self) -> None:
        if self._thread is not None:
            self._queue.put(None)
            self._thread.join(timeout=3)
            self._thread = None


# --------------------------------------------------------------------------- #
# Control plane
# --------------------------------------------------------------------------- #


def controller_config_from_env() -> ControllerConfig:
    return ControllerConfig(
        command_ttl_s=env_int("PUMP_COMMAND_TTL_S", default=30),
        ack_timeout_s=env_float("PUMP_ACK_TIMEOUT_S", default=10.0),
        confirmation_rule=env_str("PUMP_CONFIRMATION_RULE", default="either") or "either",
        mismatch_grace_s=env_float("PUMP_MISMATCH_GRACE_S", default=15.0),
        allow_simulator_source=env_bool("ALLOW_SIMULATOR_SOURCE", default=True),
        redeliver_after_s=env_float("PUMP_REDELIVER_AFTER_S", default=3.0),
        max_redeliveries=env_int("PUMP_MAX_REDELIVERIES", default=2),
    )


@dataclass
class ControlPlane:
    role: str
    bus: MessageBus
    actuator: MqttActuator
    controller: PumpController
    engine: DecisionEngine
    modes: ModeManager
    ai: Any
    alerts: AlertService
    dispatcher: TelemetryDispatcher
    clock: Callable[[], float] = time.time
    tick_interval_s: float = 2.0
    control_lease: Lease | None = None
    ingestion_lease: Lease | None = None

    def __post_init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.started = False
        self.owns_control = False

    # ------------------------------------------------------------------ lifecycle
    def start(self, register_observer: Callable | None = None) -> bool:
        """Start according to the role. Returns True if this instance owns control."""
        if self.started:
            return self.owns_control
        self.started = True

        if self.role == "disabled":
            return False

        self.bus.connect()

        if self.role == "full" and self.control_lease is not None:
            self.owns_control = self.control_lease.acquire()
            if not self.owns_control:
                holder = self.control_lease.holder()
                event_log.record_event(
                    ET.RUNTIME_STARTED, severity="warning", source_component="runtime",
                    status="command_only", reason="another process owns the control lease",
                    details={"holder": holder})
                logger.warning("Control lease held by %s; running command-only.", holder)

        elif self.role == "full":
            self.owns_control = True

        if self.owns_control:
            self.actuator.listen_for_acks(self.controller.handle_ack)
            self.dispatcher.start()
            if register_observer is not None:
                register_observer(self.dispatcher.submit)
            self._thread = threading.Thread(target=self._watchdog, name="control-watchdog", daemon=True)
            self._thread.start()
            event_log.record_event(ET.RUNTIME_STARTED, source_component="runtime", status="full",
                                   details={"instance": INSTANCE_ID})
        return self.owns_control

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
        self.dispatcher.stop()
        if self.control_lease is not None and self.owns_control:
            self.control_lease.release()
        if self.ingestion_lease is not None:
            self.ingestion_lease.release()
        try:
            self.bus.disconnect()
        except Exception:  # noqa: BLE001
            pass
        if self.owns_control:
            event_log.record_event(ET.RUNTIME_STOPPED, source_component="runtime")
        self.started = False
        self.owns_control = False

    def _watchdog(self) -> None:
        while not self._stop.is_set():
            try:
                if self.control_lease is not None and not self.control_lease.renew():
                    logger.error("Lost the control lease; stopping the watchdog.")
                    self.owns_control = False
                    return
                self.engine.tick()
                heartbeat.beat("pump_controller", "up" if self.bus.is_connected() else "degraded",
                               {"bus_connected": self.bus.is_connected()})
            except Exception:  # noqa: BLE001
                logger.exception("Watchdog iteration failed")
            self._stop.wait(self.tick_interval_s)

    # ------------------------------------------------------------------ helpers
    def submit_telemetry(self, data: dict[str, Any], received_ts: float | None = None) -> None:
        self.dispatcher.submit(data, received_ts)

    def describe(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "owns_control": self.owns_control,
            "mqtt_connected": self.bus.is_connected(),
            "control_lease": lease_holder("control"),
            "ingestion_lease": lease_holder("ingestion"),
            "dropped_for_control": self.dispatcher.dropped,
        }


def build_control_plane(
    *,
    role: str | None = None,
    bus: MessageBus | None = None,
    ai: Any = None,
    clock: Callable[[], float] = time.time,
    controller_config: ControllerConfig | None = None,
    use_leases: bool = True,
    tick_interval_s: float | None = None,
    instance_id: str | None = None,
) -> ControlPlane:
    role = role or runtime_role()
    cfg = mqtt_config()

    if bus is None:
        bus = NullBus() if role == "disabled" else PahoBus(cfg, client_id=f"aerosoil-control-{INSTANCE_ID}")

    actuator = MqttActuator(bus, cfg.pump_topic, cfg.pump_ack_topic)
    controller = PumpController(actuator, config=controller_config or controller_config_from_env(), clock=clock)
    alerts = AlertService(clock)
    ai = ai if ai is not None else AiService(clock=clock)
    engine = DecisionEngine(controller=controller, ai=ai, alerts=alerts, clock=clock)
    modes = ModeManager(controller=controller, ai=ai, alerts=alerts, clock=clock)

    return ControlPlane(
        role=role, bus=bus, actuator=actuator, controller=controller, engine=engine, modes=modes,
        ai=ai, alerts=alerts, dispatcher=TelemetryDispatcher(engine), clock=clock,
        tick_interval_s=tick_interval_s if tick_interval_s is not None else env_float("CONTROL_TICK_S", default=2.0),
        control_lease=(Lease("control", clock=clock, instance_id=instance_id)
                       if use_leases and role == "full" else None),
        ingestion_lease=(Lease("ingestion", clock=clock, instance_id=instance_id)
                         if use_leases and role == "full" else None),
    )


def start_control_plane(register_observer: Callable | None = None) -> ControlPlane | None:
    """Used by subscriber.main(): returns the running plane, or None when disabled/not owner."""
    role = runtime_role()
    if role == "disabled":
        return None

    plane = build_control_plane(role="full")

    def _observer(callback):
        if register_observer is not None:
            register_observer(lambda data, ts: callback(data, ts))

    if not plane.start(register_observer=_observer):
        plane.stop()
        print("[CONTROL] Another process owns pump control; this subscriber is ingestion-only.")
        return None

    return plane
