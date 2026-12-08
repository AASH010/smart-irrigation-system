"""PumpController - the ONE authority for pump state changes.

API routes, the AUTO engine, Manual Assist, the watchdog and the emergency
stop all call :meth:`PumpController.request`. Nobody else publishes pump
commands.

Priority order (plan 0.3): 1 emergency/critical safety stop, 2 hard
controller limits, 3 mode and preferences, 4 AUTO recommendation or MANUAL
user action.

Honesty rules
-------------
* A successful MQTT publish is NOT proof the pump changed state. A command
  is ``confirmed`` only when the configured rule (acknowledgement carrying
  the reported state, a later telemetry reading, or either) is satisfied.
* Commanded state and reported state are tracked separately and exposed with
  an explicit ``confirmation``: confirmed | unconfirmed | unknown | mismatch.
* Every command row can be summarised as a Response Block (``services.command_view``):
  PENDING | CONFIRMED | REJECTED | TIMEOUT | FAILED, derived from the lifecycle status.

ACK reliability
---------------
The device acknowledges with QoS 0 (PubSubClient cannot do better), so an ack can be lost. The device answers a
repeated ``command_id`` with its cached ack and does not act twice, which lets the backend re-deliver a command that is
still unanswered (``redeliver_after_s``, at most ``max_redeliveries`` times, never past ``expires_ts`` and never
with a longer TTL). Acks themselves are processed idempotently.

Locking
-------
Admission and state transitions run under an in-process lock AND a SQLite
``BEGIN IMMEDIATE`` transaction, so concurrent requests (even from two
processes) are serialised. The MQTT publish itself happens OUTSIDE the lock:
the network thread that delivers acknowledgements must never wait on a
thread that is waiting for the network.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from database.app_database import get_app_connection, transaction
from services import command_view, device_state, event_log
from services import event_types as ET
from services import settings_service
from services.device_state import TelemetrySnapshot
from services.mqtt_bus import PublishResult

logger = logging.getLogger(__name__)

# --- vocabulary --------------------------------------------------------------------
SOURCES = ("USER", "AUTO", "MANUAL_ASSIST", "SAFETY", "SIMULATOR")

REQUESTED, ACCEPTED, PUBLISHED, ACKNOWLEDGED = "requested", "accepted", "published", "acknowledged"
CONFIRMED, REJECTED, TIMED_OUT, FAILED = "confirmed", "rejected", "timed_out", "failed"
IN_FLIGHT = (ACCEPTED, PUBLISHED, ACKNOWLEDGED)
ALL_STATUSES = (REQUESTED, ACCEPTED, PUBLISHED, ACKNOWLEDGED, CONFIRMED, REJECTED, TIMED_OUT, FAILED)

CONFIRMED_STATE, UNCONFIRMED, UNKNOWN, MISMATCH = "confirmed", "unconfirmed", "unknown", "mismatch"

# Machine-readable rejection reasons (stable API contract)
R_NO_DEVICE = "no_device"
R_INVALID_SOURCE = "invalid_source"
R_EMERGENCY = "emergency_stop_active"
R_MODE_NOT_AUTO = "mode_not_auto"
R_ASSIST_OFF = "manual_assist_not_enabled"
R_USER_ON_IN_AUTO = "user_on_not_allowed_in_auto_mode"
R_SIM_SOURCE = "simulator_source_not_allowed"
R_SAFETY_ON = "safety_cannot_start_pump"
R_NO_PROFILE = "no_active_profile"
R_OVERRIDE = "safety_override_active"
R_TELEMETRY_MISSING = "telemetry_missing"
R_TELEMETRY_STALE = "telemetry_stale"
R_TELEMETRY_INVALID = "telemetry_invalid"
R_NO_CHANGE = "already_in_requested_state"
R_IN_FLIGHT = "command_in_flight"
R_COOLDOWN = "cooldown_active"
R_DAILY_CAP = "daily_cap_reached"


@dataclass
class ControllerConfig:
    command_ttl_s: int = 30
    ack_timeout_s: float = 10.0
    confirmation_rule: str = "either"  # ack | telemetry | either
    mismatch_grace_s: float = 15.0
    max_off_retries: int = 3
    off_retry_interval_s: float = 5.0
    safety_repeat_interval_s: float = 5.0
    off_on_unconfirmed_on: bool = True
    allow_simulator_source: bool = True
    redeliver_after_s: float = 3.0   # 0 disables re-delivery of unanswered commands
    max_redeliveries: int = 2

    def __post_init__(self) -> None:
        if self.confirmation_rule not in ("ack", "telemetry", "either"):
            raise ValueError("confirmation_rule must be ack, telemetry or either.")
        if self.command_ttl_s < 1 or self.ack_timeout_s <= 0:
            raise ValueError("command_ttl_s and ack_timeout_s must be positive.")
        if self.redeliver_after_s < 0 or self.max_redeliveries < 0:
            raise ValueError("redeliver_after_s and max_redeliveries must not be negative.")


@dataclass
class CommandResult:
    command_id: str
    accepted: bool
    status: str
    desired_state: bool
    device_id: str | None
    reason: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    idempotent_replay: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_id": self.command_id, "accepted": self.accepted, "status": self.status,
            "desired_state": self.desired_state, "device_id": self.device_id,
            "reason": self.reason, "detail": self.detail, "idempotent_replay": self.idempotent_replay,
        }


def _iso(ts: float | None) -> str | None:
    return event_log.utc_iso(ts) if ts is not None else None


def _command_dict(row, runtime=None) -> dict[str, Any]:
    data = dict(row)
    for key in ("created_ts", "expires_ts", "published_ts", "acknowledged_ts", "confirmed_ts", "updated_ts"):
        data[key.replace("_ts", "_at")] = _iso(data.get(key))
    data["desired_state"] = bool(data["desired_state"])
    if data.get("reported_state") is not None:
        data["reported_state"] = bool(data["reported_state"])
    rt = None
    if runtime is not None:
        rt = dict(runtime)
        rt["reported_at"] = _iso(rt.get("reported_ts"))
        if rt.get("reported_state") is not None:
            rt["reported_state"] = bool(rt["reported_state"])
    data["response_block"] = command_view.build_response_block(data, rt)
    return data


def _runtime_rows(conn, device_ids) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for device in {d for d in device_ids if d}:
        row = conn.execute("SELECT * FROM pump_runtime WHERE device_id = ?", (device,)).fetchone()
        if row is not None:
            out[device] = row
    return out


class PumpController:
    def __init__(
        self,
        actuator,
        *,
        config: ControllerConfig | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._actuator = actuator
        self.config = config or ControllerConfig()
        self._clock = clock
        self._lock = threading.RLock()

    # ------------------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------------------ #
    def _now(self) -> float:
        return self._clock()

    def _ev(self, conn, event_type: str, *, severity: str = "info", cmd: dict | None = None,
            device_id: str | None = None, reason: str | None = None, status: str | None = None,
            details: dict | None = None) -> None:
        event_log.record_event(
            event_type, severity=severity, source_component="pump_controller",
            device_id=device_id or (cmd or {}).get("device_id"), status=status, reason=reason,
            command_id=(cmd or {}).get("command_id"),
            correlation_id=(cmd or {}).get("correlation_id"),
            alert_id=(cmd or {}).get("alert_id"),
            recommendation_id=(cmd or {}).get("recommendation_id"),
            user_id=(cmd or {}).get("requested_by"),
            details={"source": (cmd or {}).get("source"), **(details or {})},
            conn=conn, now=self._now(),
        )

    @staticmethod
    def _runtime(conn, device_id: str, now: float):
        row = conn.execute("SELECT * FROM pump_runtime WHERE device_id = ?", (device_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO pump_runtime (device_id, updated_ts) VALUES (?, ?)", (device_id, now)
            )
            row = conn.execute("SELECT * FROM pump_runtime WHERE device_id = ?", (device_id,)).fetchone()
        return row

    @staticmethod
    def _open_session(conn, device_id: str):
        return conn.execute(
            "SELECT * FROM pump_sessions WHERE device_id = ? AND ended_ts IS NULL "
            "ORDER BY session_id DESC LIMIT 1", (device_id,),
        ).fetchone()

    def _start_session(self, conn, device_id: str, now: float, source: str) -> None:
        if self._open_session(conn, device_id) is None:
            conn.execute(
                "INSERT INTO pump_sessions (device_id, started_ts, start_source) VALUES (?, ?, ?)",
                (device_id, now, source),
            )

    def _end_session(self, conn, device_id: str, now: float, source: str, reason: str) -> None:
        conn.execute(
            "UPDATE pump_sessions SET ended_ts = ?, end_source = ?, end_reason = ? "
            "WHERE device_id = ? AND ended_ts IS NULL", (now, source, reason, device_id),
        )

    @staticmethod
    def _daily_usage_s(conn, device_id: str, now: float) -> float:
        window_start = now - 86_400
        total = 0.0
        for row in conn.execute(
            "SELECT started_ts, ended_ts FROM pump_sessions WHERE device_id = ? "
            "AND (ended_ts IS NULL OR ended_ts > ?)", (device_id, window_start),
        ):
            start = max(row["started_ts"], window_start)
            end = row["ended_ts"] if row["ended_ts"] is not None else now
            total += max(0.0, end - start)
        return total

    def _pump_state_event(self, conn, device_id: str, rt, source: str | None, command_id: str | None,
                          note: str) -> None:
        conn.execute(
            "INSERT INTO pump_state_events (device_id, occurred_ts, commanded_state, reported_state, "
            "confirmation, source, command_id, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (device_id, self._now(), rt["commanded_state"], rt["reported_state"], rt["confirmation"],
             source, command_id, note),
        )

    def _resolve_device(self, device_id: str | None) -> str | None:
        return device_id or device_state.default_device()

    # ------------------------------------------------------------------------------ #
    # request (the only entry point that can start/stop the pump)
    # ------------------------------------------------------------------------------ #
    def request(
        self,
        desired_state: bool,
        source: str,
        *,
        device_id: str | None = None,
        reason: str | None = None,
        requested_by: str | None = None,
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
        recommendation_id: str | None = None,
        alert_id: str | None = None,
    ) -> CommandResult:
        if not isinstance(desired_state, bool):
            raise TypeError("desired_state must be a bool.")

        command_id = uuid.uuid4().hex
        now = self._now()
        device = self._resolve_device(device_id)

        with self._lock:
            outcome = self._admit(
                command_id, desired_state, source, device, reason, requested_by,
                idempotency_key, correlation_id, recommendation_id, alert_id, now,
            )

        if isinstance(outcome, CommandResult):
            return outcome

        # --- publish OUTSIDE the lock -------------------------------------------------
        cmd, previous = outcome
        payload = {
            "command_id": cmd["command_id"], "device_id": cmd["device_id"],
            "pump_state": bool(cmd["desired_state"]), "issued_at": int(cmd["created_ts"]),
            "expires_at": int(cmd["expires_ts"]), "source": cmd["source"],
        }
        publish_started = self._now()
        try:
            result = self._actuator.send(payload)
        except Exception as exc:  # noqa: BLE001 - adapter bugs must not skip the bookkeeping
            result = PublishResult(False, False, f"{type(exc).__name__}: {exc}")
        publish_ms = round(max(0.0, self._now() - publish_started) * 1000.0, 1)

        with self._lock:
            return self._after_publish(cmd, previous, result, publish_ms)

    # -- admission ----------------------------------------------------------------------
    def _admit(self, command_id, desired, source, device, reason, requested_by, idem_key,
               correlation_id, recommendation_id, alert_id, now):
        with transaction() as conn:
            if idem_key:
                existing = conn.execute(
                    "SELECT * FROM pump_commands WHERE idempotency_key = ?", (idem_key,)
                ).fetchone()
                if existing is not None:
                    return CommandResult(
                        existing["command_id"], existing["status"] not in (REJECTED, FAILED),
                        existing["status"], bool(existing["desired_state"]), existing["device_id"],
                        existing["failure_reason"], idempotent_replay=True,
                    )

            mode = settings_service.current_mode()
            profile = settings_service.get_active_profile()
            conn.execute(
                """
                INSERT INTO pump_commands
                    (command_id, idempotency_key, device_id, desired_state, source, reason, requested_by,
                     mode_at_request, status, created_ts, expires_ts, profile_id, profile_version,
                     correlation_id, recommendation_id, alert_id, updated_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (command_id, idem_key, device or "", int(desired), source, reason, requested_by, mode,
                 REQUESTED, now, now + self.config.command_ttl_s,
                 profile["profile_id"] if profile else None, profile["version"] if profile else None,
                 correlation_id, recommendation_id, alert_id, now),
            )
            cmd = dict(conn.execute("SELECT * FROM pump_commands WHERE command_id = ?", (command_id,)).fetchone())
            self._ev(conn, ET.PUMP_COMMAND_REQUESTED, cmd=cmd,
                     details={"desired_state": desired, "mode": mode, "reason": reason})

            rejection = self._evaluate(conn, desired, source, device, mode, profile, now)

            if rejection is not None:
                code, detail = rejection
                conn.execute(
                    "UPDATE pump_commands SET status = ?, failure_reason = ?, updated_ts = ? WHERE command_id = ?",
                    (REJECTED, code, now, command_id),
                )
                self._ev(conn, ET.PUMP_COMMAND_REJECTED, severity="warning", cmd=cmd, reason=code,
                         status=REJECTED, details={"desired_state": desired, **detail})
                return CommandResult(command_id, False, REJECTED, desired, device or None, code, detail)

            # ---- accepted: update runtime atomically with the decision ----
            rt = self._runtime(conn, device, now)
            previous = {"commanded_state": rt["commanded_state"], "confirmation": rt["confirmation"],
                        "commanded_ts": rt["commanded_ts"], "last_off_ts": rt["last_off_ts"],
                        "cycle_seq": rt["cycle_seq"], "opened_session": False}

            # A new command supersedes any older in-flight command for this device.
            for old in conn.execute(
                "SELECT command_id FROM pump_commands WHERE device_id = ? AND status IN (?, ?, ?) "
                "AND command_id != ?", (device, *IN_FLIGHT, command_id),
            ).fetchall():
                conn.execute(
                    "UPDATE pump_commands SET status = ?, failure_reason = ?, updated_ts = ? WHERE command_id = ?",
                    (FAILED, f"superseded_by:{command_id}", now, old["command_id"]),
                )

            if desired:
                had_session = self._open_session(conn, device) is not None
                self._start_session(conn, device, now, source)
                previous["opened_session"] = not had_session
                conn.execute(
                    "UPDATE pump_runtime SET commanded_state = 1, commanded_ts = ?, confirmation = ?, "
                    "last_command_id = ?, updated_ts = ? WHERE device_id = ?",
                    (now, UNCONFIRMED, command_id, now, device),
                )
            else:
                self._end_session(conn, device, now, source, reason or "off_command")
                conn.execute(
                    "UPDATE pump_runtime SET commanded_state = 0, commanded_ts = ?, confirmation = ?, "
                    "last_command_id = ?, last_off_ts = ?, cycle_seq = cycle_seq + 1, updated_ts = ? "
                    "WHERE device_id = ?",
                    (now, UNCONFIRMED, command_id, now, now, device),
                )

            conn.execute(
                "UPDATE pump_commands SET status = ?, updated_ts = ? WHERE command_id = ?",
                (ACCEPTED, now, command_id),
            )
            cmd["status"] = ACCEPTED
            self._ev(conn, ET.PUMP_COMMAND_ACCEPTED, cmd=cmd, status=ACCEPTED,
                     details={"desired_state": desired, "mode": mode})
            self._pump_state_event(conn, device, self._runtime(conn, device, now), source, command_id,
                                   "command accepted")
            return cmd, previous

    def _evaluate(self, conn, desired, source, device, mode, profile, now):
        """Return ``(reason_code, detail)`` to reject, or ``None`` to accept."""
        if source not in SOURCES:
            return R_INVALID_SOURCE, {"allowed_sources": list(SOURCES)}
        if not device:
            return R_NO_DEVICE, {}

        if source == "SIMULATOR" and not self.config.allow_simulator_source:
            return R_SIM_SOURCE, {}
        if source == "SAFETY" and desired:
            return R_SAFETY_ON, {}
        if source == "AUTO" and mode != "AUTO":
            return R_MODE_NOT_AUTO, {"mode": mode}
        if source == "MANUAL_ASSIST" and (mode != "MANUAL" or not settings_service.manual_assist_enabled()):
            return R_ASSIST_OFF, {"mode": mode}
        if source == "USER" and desired and mode == "AUTO":
            return R_USER_ON_IN_AUTO, {"mode": mode}

        rt = self._runtime(conn, device, now)

        if not desired:
            # Turning OFF is the safe direction: allowed from every source, in every
            # mode, with stale telemetry, and during emergency stop.
            commanded_off = rt["commanded_state"] == 0
            reported_on = rt["reported_state"] == 1
            if (source != "SAFETY" and commanded_off and not reported_on
                    and rt["confirmation"] == CONFIRMED_STATE):
                return R_NO_CHANGE, {}
            return None

        # ---- everything below applies to ON only ----
        if settings_service.emergency_stop_active():
            return R_EMERGENCY, {}
        if profile is None:
            return R_NO_PROFILE, {}
        if rt["safety_override_active"]:
            return R_OVERRIDE, {"reason": rt["safety_override_reason"]}

        snapshot = device_state.get(device)
        fresh = device_state.freshness(snapshot, profile["sensor_freshness_s"], now)
        if fresh["status"] == "missing":
            return R_TELEMETRY_MISSING, fresh
        if fresh["status"] == "stale":
            return R_TELEMETRY_STALE, fresh
        if fresh["status"] == "invalid" or not device_state.moisture_usable(snapshot):
            return R_TELEMETRY_INVALID, fresh

        if rt["commanded_state"] == 1 and self._open_session(conn, device) is not None:
            return R_NO_CHANGE, {}

        inflight_window = self.config.command_ttl_s + self.config.ack_timeout_s
        inflight = conn.execute(
            "SELECT command_id, desired_state FROM pump_commands WHERE device_id = ? "
            "AND status IN (?, ?, ?) AND created_ts > ?",
            (device, *IN_FLIGHT, now - inflight_window),
        ).fetchone()
        if inflight is not None:
            return R_IN_FLIGHT, {"command_id": inflight["command_id"]}

        if rt["last_off_ts"] is not None:
            remaining = profile["min_off_s"] - (now - rt["last_off_ts"])
            if remaining > 0:
                return R_COOLDOWN, {"remaining_s": round(remaining, 1)}

        cap = profile["daily_cap_s"]
        if cap is not None:
            used = self._daily_usage_s(conn, device, now)
            if used >= cap:
                return R_DAILY_CAP, {"used_s": round(used, 1), "cap_s": cap}

        return None

    # -- after publish ---------------------------------------------------------------------
    def _after_publish(self, cmd: dict, previous: dict, result: PublishResult, publish_ms: float = 0.0) -> CommandResult:
        now = self._now()
        device = cmd["device_id"]
        desired = bool(cmd["desired_state"])

        with transaction() as conn:
            if not result.sent:
                conn.execute(
                    "UPDATE pump_commands SET status = ?, failure_reason = ?, updated_ts = ? "
                    "WHERE command_id = ? AND status IN (?, ?)",
                    (FAILED, f"publish_failed: {result.error}", now, cmd["command_id"], ACCEPTED, REQUESTED),
                )
                if desired:
                    # The ON command never left this process: roll the runtime back.
                    if previous["opened_session"]:
                        conn.execute(
                            "DELETE FROM pump_sessions WHERE device_id = ? AND ended_ts IS NULL AND started_ts = ?",
                            (device, cmd["created_ts"]),
                        )
                    conn.execute(
                        "UPDATE pump_runtime SET commanded_state = ?, commanded_ts = ?, confirmation = ?, "
                        "updated_ts = ? WHERE device_id = ?",
                        (previous["commanded_state"], previous["commanded_ts"], UNKNOWN, now, device),
                    )
                else:
                    # We WANT it off but could not say so: physical state is unknown.
                    conn.execute(
                        "UPDATE pump_runtime SET confirmation = ?, updated_ts = ? WHERE device_id = ?",
                        (UNKNOWN, now, device),
                    )
                self._ev(conn, ET.PUMP_COMMAND_PUBLISH_FAILED, severity="error", cmd=cmd,
                         reason=result.error, status=FAILED, details={"desired_state": desired})
                return CommandResult(cmd["command_id"], False, FAILED, desired, device,
                                     "publish_failed", {"error": result.error})

            conn.execute(
                "UPDATE pump_commands SET status = ?, published_ts = ?, updated_ts = ? "
                "WHERE command_id = ? AND status = ?",
                (PUBLISHED, now, now, cmd["command_id"], ACCEPTED),
            )
            conn.execute(
                "UPDATE pump_commands SET published_ts = COALESCE(published_ts, ?), last_publish_ts = ?, "
                "publish_duration_ms = ? WHERE command_id = ?",
                (now, now, publish_ms, cmd["command_id"]),
            )
            self._ev(conn, ET.PUMP_COMMAND_PUBLISHED, cmd=cmd, status=PUBLISHED,
                     details={"broker_confirmed": result.confirmed, "desired_state": desired,
                              "broker_publish_ms": publish_ms,   # backend -> broker only, NOT device reception
                              **({"warning": result.error} if result.error else {})})
            status = conn.execute(
                "SELECT status FROM pump_commands WHERE command_id = ?", (cmd["command_id"],)
            ).fetchone()["status"]

        return CommandResult(cmd["command_id"], True, status, desired, device, None,
                             {"broker_confirmed": result.confirmed})

    # ------------------------------------------------------------------------------ #
    # acknowledgements and reported state
    # ------------------------------------------------------------------------------ #
    def handle_ack(self, payload: dict) -> None:
        command_id = payload.get("command_id")
        result = payload.get("result")
        reported = payload.get("reported_state")
        reported = reported if isinstance(reported, bool) else None
        mode = payload.get("operating_mode")
        mode = mode if mode in ("SIMULATION", "PHYSICAL") else None      # reported by the DEVICE
        processing = payload.get("processing_ms")
        processing = (float(processing) if isinstance(processing, (int, float)) and not isinstance(processing, bool)
                      and processing >= 0 else None)                      # device millis() delta, not backend time
        now = self._now()

        if not isinstance(command_id, str) or result not in ("accepted", "rejected"):
            event_log.record_event(
                ET.PUMP_COMMAND_ACKNOWLEDGED, severity="warning", source_component="pump_controller",
                status="malformed", reason="malformed acknowledgement", details={"payload": str(payload)[:300]},
            )
            return

        with self._lock, transaction() as conn:
            row = conn.execute("SELECT * FROM pump_commands WHERE command_id = ?", (command_id,)).fetchone()
            if row is None:
                self._ev(conn, ET.PUMP_COMMAND_ACKNOWLEDGED, severity="warning", device_id=payload.get("device_id"),
                         status="unknown_command", reason="acknowledgement for an unknown command",
                         details={"command_id": command_id})
                return

            cmd = dict(row)
            device = cmd["device_id"]
            desired = bool(cmd["desired_state"])

            sender = payload.get("device_id")
            if isinstance(sender, str) and sender and sender != device:          # device id validation
                self._ev(conn, ET.PUMP_COMMAND_ACKNOWLEDGED, severity="warning", cmd=cmd, status="wrong_device",
                         reason="acknowledgement from a different device than the command's target",
                         details={"ack_device_id": sender[:64]})
                return

            first_ack = (cmd.get("ack_count") or 0) == 0
            ack_latency_ms = (round(max(0.0, now - (cmd["published_ts"] or cmd["created_ts"])) * 1000.0, 1))
            timing = {"ack_latency_ms": ack_latency_ms,          # backend clock: publish -> ack processed
                      "device_processing_ms": processing,        # device clock: callback -> ack built
                      "operating_mode": mode, "ack_count": (cmd.get("ack_count") or 0) + 1}

            conn.execute(
                "UPDATE pump_commands SET ack_count = ack_count + 1, "
                "device_operating_mode = COALESCE(?, device_operating_mode), "
                "device_processing_ms = COALESCE(device_processing_ms, ?) WHERE command_id = ?",
                (mode, processing, command_id),
            )
            if mode is not None:
                self._runtime(conn, device, now)
                conn.execute("UPDATE pump_runtime SET device_operating_mode = ? WHERE device_id = ?", (mode, device))

            # A finished command is never rewritten by a repeated / replayed / contradictory ack. (A replayed ack
            # also carries the state at the time of the first answer, so it must not overwrite the runtime state.)
            contradictory = cmd["status"] == CONFIRMED and result == "rejected"
            if contradictory or (not first_ack and cmd["status"] in (CONFIRMED, REJECTED)):
                self._ev(conn, ET.PUMP_ACK_DUPLICATE, severity="warning" if contradictory else "info", cmd=cmd,
                         status="contradictory" if contradictory else "duplicate",
                         reason="rejection arrived for a command that is already confirmed; ignored"
                         if contradictory else None,
                         details={**timing, "result": result, "lifecycle_status": cmd["status"]})
                return

            rt = self._runtime(conn, device, now)

            if result == "rejected":
                reason = str(payload.get("reason") or "unspecified")[:200]
                conn.execute(
                    "UPDATE pump_commands SET status = ?, ack_result = ?, acknowledged_ts = ?, reported_state = ?, "
                    "failure_reason = ?, updated_ts = ? WHERE command_id = ?",
                    (REJECTED, "rejected", now, None if reported is None else int(reported),
                     f"device_rejected:{reason}", now, command_id),
                )
                if desired:
                    self._end_session(conn, device, now, "DEVICE", "device_rejected")
                if reported is not None:
                    conn.execute(
                        "UPDATE pump_runtime SET commanded_state = ?, reported_state = ?, reported_ts = ?, "
                        "confirmation = ?, updated_ts = ? WHERE device_id = ?",
                        (int(reported), int(reported), now, CONFIRMED_STATE, now, device),
                    )
                else:
                    conn.execute(
                        "UPDATE pump_runtime SET confirmation = ?, updated_ts = ? WHERE device_id = ?",
                        (UNKNOWN, now, device),
                    )
                self._ev(conn, ET.PUMP_COMMAND_DEVICE_REJECTED, severity="warning", cmd=cmd, reason=reason,
                         status=REJECTED, details={"reported_state": reported, "desired_state": desired, **timing})
                return

            # accepted
            if cmd["status"] in (ACCEPTED, PUBLISHED, TIMED_OUT, REQUESTED):
                conn.execute(
                    "UPDATE pump_commands SET status = ?, ack_result = ?, acknowledged_ts = ?, reported_state = ?, "
                    "updated_ts = ? WHERE command_id = ?",
                    (ACKNOWLEDGED, "accepted", now, None if reported is None else int(reported), now, command_id),
                )
                self._ev(conn, ET.PUMP_COMMAND_ACKNOWLEDGED, cmd=cmd, status=ACKNOWLEDGED,
                         details={"reported_state": reported, "late": cmd["status"] == TIMED_OUT, **timing})
            elif cmd["status"] == ACKNOWLEDGED and reported is not None and cmd.get("reported_state") is None:
                conn.execute("UPDATE pump_commands SET reported_state = ?, updated_ts = ? WHERE command_id = ?",
                             (int(reported), now, command_id))

            if reported is not None:
                conn.execute(
                    "UPDATE pump_runtime SET reported_state = ?, reported_ts = ?, updated_ts = ? WHERE device_id = ?",
                    (int(reported), now, now, device),
                )

            if (reported is not None and reported == desired
                    and self.config.confirmation_rule in ("ack", "either")):
                self._confirm(conn, cmd, now, "acknowledgement")
            elif reported is not None and reported != desired:
                self._ev(conn, ET.PUMP_STATE_MISMATCH, severity="error", cmd=cmd,
                         reason="device accepted the command but reports the opposite state",
                         details={"desired_state": desired, "reported_state": reported})
                conn.execute(
                    "UPDATE pump_runtime SET confirmation = ?, updated_ts = ? WHERE device_id = ?",
                    (MISMATCH, now, device),
                )

    def _confirm(self, conn, cmd: dict, now: float, via: str) -> None:
        device = cmd["device_id"]
        desired = bool(cmd["desired_state"])
        row = conn.execute("SELECT status FROM pump_commands WHERE command_id = ?", (cmd["command_id"],)).fetchone()
        if row is None or row["status"] == CONFIRMED:
            return

        conn.execute(
            "UPDATE pump_commands SET status = ?, confirmed_ts = ?, updated_ts = ?, "
            "failure_reason = NULL WHERE command_id = ?",
            (CONFIRMED, now, now, cmd["command_id"]),
        )
        conn.execute(
            "UPDATE pump_runtime SET confirmation = ?, reported_state = ?, reported_ts = ?, "
            "off_retry_count = 0, updated_ts = ? WHERE device_id = ? AND last_command_id = ?",
            (CONFIRMED_STATE, int(desired), now, now, device, cmd["command_id"]),
        )
        self._ev(conn, ET.PUMP_COMMAND_CONFIRMED, cmd=cmd, status=CONFIRMED,
                 details={"confirmed_via": via, "desired_state": desired,
                          "created_to_confirmed_ms": round(max(0.0, now - cmd["created_ts"]) * 1000.0, 1),
                          "published_to_confirmed_ms": round(max(0.0, now - (cmd["published_ts"] or cmd["created_ts"])) * 1000.0, 1)})

        rt = self._runtime(conn, device, now)
        self._pump_state_event(conn, device, rt, cmd["source"], cmd["command_id"], f"confirmed via {via}")

        if (not desired and rt["safety_override_active"] and rt["last_command_id"] == cmd["command_id"]
                and not settings_service.emergency_stop_active()):
            conn.execute(
                "UPDATE pump_runtime SET safety_override_active = 0, safety_override_reason = NULL "
                "WHERE device_id = ?", (device,),
            )
            self._ev(conn, ET.PUMP_SAFETY_CLEARED, cmd=cmd, device_id=device,
                     reason="pump confirmed OFF after safety stop")

    def handle_telemetry(self, snapshot: TelemetrySnapshot, now: float | None = None) -> None:
        """Reconcile reported state; confirm commands; detect mismatches; check safety."""
        now = now if now is not None else self._now()
        device = snapshot.device_id
        reported = snapshot.pump_state
        safety_action: tuple[str, str] | None = None

        with self._lock, transaction() as conn:
            rt = self._runtime(conn, device, now)
            previous_reported = rt["reported_state"]

            conn.execute(
                "UPDATE pump_runtime SET reported_state = ?, reported_ts = ?, updated_ts = ? WHERE device_id = ?",
                (int(reported), now, now, device),
            )

            if previous_reported is None and rt["last_command_id"] is None:
                # First sight of this device (or a controller restart without history):
                # adopt the reported state instead of guessing.
                conn.execute(
                    "UPDATE pump_runtime SET commanded_state = ?, confirmation = ?, updated_ts = ? "
                    "WHERE device_id = ?", (int(reported), CONFIRMED_STATE, now, device),
                )
                if reported:
                    self._start_session(conn, device, now, "ADOPTED")
                self._ev(conn, ET.PUMP_STATE_REPORTED, device_id=device, status="adopted",
                         details={"reported_state": reported, "note": "runtime accounting starts now"})
                return

            if previous_reported is not None and bool(previous_reported) != reported:
                self._ev(conn, ET.PUMP_STATE_REPORTED, device_id=device, status="changed",
                         details={"reported_state": reported, "previous": bool(previous_reported)})

            rt = self._runtime(conn, device, now)
            inflight = conn.execute(
                "SELECT * FROM pump_commands WHERE device_id = ? AND status IN (?, ?, ?) "
                "ORDER BY created_ts DESC LIMIT 1", (device, *IN_FLIGHT),
            ).fetchone()

            if (inflight is not None and self.config.confirmation_rule in ("telemetry", "either")
                    and snapshot.timestamp > inflight["created_ts"]
                    and reported == bool(inflight["desired_state"])):
                self._confirm(conn, dict(inflight), now, "telemetry")
                return

            if inflight is not None:
                return  # wait for the command to settle before judging a mismatch

            commanded = bool(rt["commanded_state"])
            settled_long_enough = (
                rt["commanded_ts"] is not None
                and now - rt["commanded_ts"] > self.config.mismatch_grace_s
                and snapshot.timestamp > rt["commanded_ts"] + self.config.mismatch_grace_s
            )

            if reported != commanded and settled_long_enough:
                conn.execute("UPDATE pump_runtime SET confirmation = ? WHERE device_id = ?", (MISMATCH, device))
                self._ev(conn, ET.PUMP_STATE_MISMATCH, severity="error", device_id=device,
                         reason="reported pump state differs from the commanded state",
                         details={"commanded_state": commanded, "reported_state": reported})
                if reported and not commanded:
                    safety_action = ("state_mismatch_reported_on", "Pump reports ON while OFF was commanded")
                else:
                    # Pump is not running although we commanded ON: stop accounting; never retry ON.
                    self._end_session(conn, device, now, "DEVICE", "device_reported_off")
                    conn.execute(
                        "UPDATE pump_runtime SET commanded_state = 0, last_off_ts = ?, cycle_seq = cycle_seq + 1 "
                        "WHERE device_id = ?", (now, device),
                    )
            elif reported == commanded and rt["confirmation"] in (MISMATCH, UNKNOWN, UNCONFIRMED) and settled_long_enough:
                conn.execute("UPDATE pump_runtime SET confirmation = ? WHERE device_id = ?", (CONFIRMED_STATE, device))

        if safety_action:
            self._safety_stop(device, *safety_action)
        self._check_device(device, snapshot=snapshot, now=now)

    # ------------------------------------------------------------------------------ #
    # safety: runtime limit, stale sensors, retries, timeouts
    # ------------------------------------------------------------------------------ #
    def tick(self, now: float | None = None) -> dict[str, int]:
        """Periodic watchdog. Safe to call frequently and from any thread."""
        now = now if now is not None else self._now()
        stats = {"timed_out": 0, "safety_stops": 0, "retries": 0, "redelivered": 0}

        stats["redelivered"] = self._redeliver_unanswered(now)
        stats["timed_out"] = self._expire_commands(now)

        conn = get_app_connection()
        try:
            devices = [r["device_id"] for r in conn.execute("SELECT device_id FROM pump_runtime")]
        finally:
            conn.close()

        for device in devices:
            stats["safety_stops"] += self._check_device(device, snapshot=None, now=now)
            stats["retries"] += self._retry_off(device, now)

        return stats

    def _redeliver_unanswered(self, now: float) -> int:
        """Re-publish commands whose acknowledgement has not been seen (the ack may have been lost: it is QoS 0).

        Same command_id, same issued_at / expires_at (the TTL is never extended). The device answers a repeated id
        with its cached ack and does not act a second time, so this is safe. Only ``published`` commands qualify:
        once any ack has arrived there is nothing left to ask for.
        """
        if self.config.redeliver_after_s <= 0:
            return 0
        with self._lock:
            conn = get_app_connection()
            try:
                rows = conn.execute(
                    "SELECT * FROM pump_commands WHERE status = ? AND expires_ts > ? AND publish_attempts < ?",
                    (PUBLISHED, now, 1 + self.config.max_redeliveries),
                ).fetchall()
            finally:
                conn.close()
        sent = 0
        for row in rows:
            last = row["last_publish_ts"] or row["published_ts"] or row["created_ts"]
            if now - last < self.config.redeliver_after_s:
                continue
            payload = {
                "command_id": row["command_id"], "device_id": row["device_id"],
                "pump_state": bool(row["desired_state"]), "issued_at": int(row["created_ts"]),
                "expires_at": int(row["expires_ts"]), "source": row["source"],
            }
            try:
                result = self._actuator.send(payload)
            except Exception as exc:  # noqa: BLE001
                result = PublishResult(False, False, f"{type(exc).__name__}: {exc}")
            if not result.sent:
                continue
            with self._lock, transaction() as conn:
                conn.execute(
                    "UPDATE pump_commands SET publish_attempts = publish_attempts + 1, last_publish_ts = ?, "
                    "updated_ts = ? WHERE command_id = ? AND status = ?",
                    (now, now, row["command_id"], PUBLISHED),
                )
                self._ev(conn, ET.PUMP_COMMAND_REDELIVERED, cmd=dict(row), status=PUBLISHED,
                         details={"attempt": row["publish_attempts"] + 1, "since_last_publish_s": round(now - last, 1),
                                  "reason": "no device acknowledgement yet"})
            sent += 1
        return sent

    def _expire_commands(self, now: float) -> int:
        timed_out = 0
        stop_devices: list[str] = []

        with self._lock, transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM pump_commands WHERE status IN (?, ?, ?)", IN_FLIGHT
            ).fetchall()
            for row in rows:
                started = row["published_ts"] or row["created_ts"]
                if now - started <= self.config.ack_timeout_s:
                    continue
                cmd = dict(row)
                reason = "confirmation_timeout" if row["status"] == ACKNOWLEDGED else "ack_timeout"
                conn.execute(
                    "UPDATE pump_commands SET status = ?, failure_reason = ?, updated_ts = ? WHERE command_id = ?",
                    (TIMED_OUT, reason, now, row["command_id"]),
                )
                conn.execute(
                    "UPDATE pump_runtime SET confirmation = ?, updated_ts = ? "
                    "WHERE device_id = ? AND last_command_id = ?",
                    (UNKNOWN, now, row["device_id"], row["command_id"]),
                )
                self._ev(conn, ET.PUMP_COMMAND_TIMED_OUT, severity="error", cmd=cmd, reason=reason,
                         status=TIMED_OUT, details={"desired_state": bool(row["desired_state"])})
                self._ev(conn, ET.PUMP_STATE_UNKNOWN, severity="warning", cmd=cmd,
                         reason="pump state could not be confirmed")
                timed_out += 1
                if row["desired_state"] and self.config.off_on_unconfirmed_on:
                    stop_devices.append(row["device_id"])

        for device in set(stop_devices):
            self._safety_stop(device, "unconfirmed_on_command",
                              "ON command was never confirmed; stopping as a precaution")
        return timed_out

    def _check_device(self, device: str, snapshot: TelemetrySnapshot | None, now: float) -> int:
        """Max runtime / daily cap / stale-sensor protection. Returns stops issued."""
        profile = settings_service.get_active_profile()

        conn = get_app_connection()
        try:
            rt = conn.execute("SELECT * FROM pump_runtime WHERE device_id = ?", (device,)).fetchone()
            if rt is None:
                return 0
            running = bool(rt["commanded_state"]) or rt["reported_state"] == 1
            if not running:
                return 0
            session = self._open_session(conn, device)
            used_today = self._daily_usage_s(conn, device, now)
        finally:
            conn.close()

        if profile is None:
            return self._safety_stop(device, "no_profile_while_on",
                                     "Pump is ON but no active plant profile defines safety limits") or 0

        if session is not None:
            elapsed = now - session["started_ts"]
            if elapsed >= profile["max_runtime_s"]:
                return int(self._safety_stop(
                    device, "max_runtime_reached",
                    f"Maximum continuous runtime of {profile['max_runtime_s']}s reached"))
            cap = profile["daily_cap_s"]
            if cap is not None and used_today >= cap:
                return int(self._safety_stop(device, "daily_cap_reached",
                                             f"Daily watering cap of {cap}s reached"))

        latest = snapshot or device_state.get(device)
        fresh = device_state.freshness(latest, profile["sensor_freshness_s"], now)
        if fresh["status"] in ("stale", "missing", "invalid"):
            return int(self._safety_stop(
                device, "stale_telemetry_while_on",
                f"Telemetry is {fresh['status']} while the pump is ON"))
        if not device_state.moisture_usable(latest):
            return int(self._safety_stop(device, "invalid_moisture_while_on",
                                         "Moisture reading is unusable while the pump is ON"))
        return 0

    def _retry_off(self, device: str, now: float) -> int:
        """Keep trying to stop a pump whose OFF command failed or timed out."""
        conn = get_app_connection()
        try:
            rt = conn.execute("SELECT * FROM pump_runtime WHERE device_id = ?", (device,)).fetchone()
            last = conn.execute(
                "SELECT status FROM pump_commands WHERE command_id = ?", (rt["last_command_id"],)
            ).fetchone() if rt and rt["last_command_id"] else None
            inflight = conn.execute(
                "SELECT 1 FROM pump_commands WHERE device_id = ? AND status IN (?, ?, ?)", (device, *IN_FLIGHT)
            ).fetchone()
        finally:
            conn.close()

        if rt is None or inflight is not None or last is None:
            return 0
        needs_off = (rt["commanded_state"] == 0 and rt["safety_override_active"]
                     and rt["confirmation"] != CONFIRMED_STATE and last["status"] in (FAILED, TIMED_OUT))
        if not needs_off:
            return 0
        return int(self._safety_stop(device, rt["safety_override_reason"] or "off_retry",
                                     "Retrying OFF: previous stop was not confirmed"))

    def _safety_stop(self, device: str, code: str, message: str) -> bool:
        """Mandatory protection: always stop, never depends on mode or preferences.

        Repeats are throttled to ``off_retry_interval_s``. After
        ``max_off_retries`` unconfirmed repeats a CRITICAL event tells the
        operator that manual intervention is required (attempts continue).
        """
        now = self._now()
        with self._lock:
            with transaction() as conn:
                rt = self._runtime(conn, device, now)
                active = bool(rt["safety_override_active"])
                if active and rt["last_safety_ts"] is not None \
                        and now - rt["last_safety_ts"] < self.config.off_retry_interval_s:
                    return False

                attempts = rt["off_retry_count"] + (1 if active else 0)
                conn.execute(
                    "UPDATE pump_runtime SET safety_override_active = 1, safety_override_reason = ?, "
                    "last_safety_ts = ?, off_retry_count = ?, updated_ts = ? WHERE device_id = ?",
                    (rt["safety_override_reason"] if active else code, now, attempts, now, device),
                )
                if not active:  # one critical event per trigger, not one per retry
                    self._ev(conn, ET.PUMP_SAFETY_STOP, severity="critical", device_id=device, reason=message,
                             status=code, details={"code": code, "source": "SAFETY"})
                elif attempts == self.config.max_off_retries:
                    self._ev(conn, ET.PUMP_STATE_UNKNOWN, severity="critical", device_id=device,
                             reason="could not confirm OFF after repeated attempts; manual intervention required",
                             details={"attempts": attempts, "code": rt["safety_override_reason"]})

        self.request(False, "SAFETY", device_id=device, reason=code)
        return True

    # ------------------------------------------------------------------------------ #
    # emergency stop
    # ------------------------------------------------------------------------------ #
    def emergency_stop(self, *, actor: str | None = None, reason: str | None = None) -> list[CommandResult]:
        settings_service.set_emergency_stop(True, actor=actor, reason=reason or "emergency stop")
        devices = device_state.known_devices()
        results = []
        for device in devices:
            now = self._now()
            with transaction() as conn:
                self._runtime(conn, device, now)
                conn.execute(
                    "UPDATE pump_runtime SET safety_override_active = 1, safety_override_reason = 'emergency_stop', "
                    "last_safety_ts = ?, updated_ts = ? WHERE device_id = ?", (now, now, device),
                )
            results.append(self.request(False, "SAFETY", device_id=device, reason="emergency_stop",
                                        requested_by=actor))
        return results

    def clear_emergency_stop(self, *, actor: str | None = None) -> None:
        settings_service.set_emergency_stop(False, actor=actor, reason="emergency stop cleared")
        now = self._now()
        with transaction() as conn:
            for row in conn.execute(
                "SELECT device_id FROM pump_runtime WHERE safety_override_reason = 'emergency_stop'"
            ).fetchall():
                rt = self._runtime(conn, row["device_id"], now)
                if rt["confirmation"] == CONFIRMED_STATE and rt["commanded_state"] == 0:
                    conn.execute(
                        "UPDATE pump_runtime SET safety_override_active = 0, safety_override_reason = NULL "
                        "WHERE device_id = ?", (row["device_id"],),
                    )

    # ------------------------------------------------------------------------------ #
    # read side
    # ------------------------------------------------------------------------------ #
    def get_command(self, command_id: str) -> dict[str, Any] | None:
        conn = get_app_connection()
        try:
            row = conn.execute("SELECT * FROM pump_commands WHERE command_id = ?", (command_id,)).fetchone()
            runtime = _runtime_rows(conn, [row["device_id"]] if row else []).get(row["device_id"]) if row else None
        finally:
            conn.close()
        return _command_dict(row, runtime) if row else None

    def list_commands(self, *, device_id: str | None = None, status: str | None = None,
                      limit: int = 50) -> list[dict[str, Any]]:
        conditions, params = [], []
        if device_id:
            conditions.append("device_id = ?")
            params.append(device_id)
        if status:
            conditions.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        conn = get_app_connection()
        try:
            rows = conn.execute(
                f"SELECT * FROM pump_commands {where} ORDER BY created_ts DESC LIMIT ?", (*params, limit)
            ).fetchall()
            runtimes = _runtime_rows(conn, [r["device_id"] for r in rows])
        finally:
            conn.close()
        return [_command_dict(r, runtimes.get(r["device_id"])) for r in rows]

    def status(self, device_id: str | None = None) -> dict[str, Any]:
        """Truthful pump status (plan 2.4)."""
        now = self._now()
        device = self._resolve_device(device_id)
        mode = settings_service.get_mode()["mode"]
        profile = settings_service.get_active_profile()
        emergency = settings_service.emergency_stop_active()

        base: dict[str, Any] = {
            "device_id": device, "mode": mode, "emergency_stop_active": emergency,
            "manual_assist_enabled": settings_service.manual_assist_enabled(),
        }
        if device is None:
            return {**base, "commanded_state": None, "reported_state": None, "is_confirmed": False,
                    "confirmation": UNKNOWN, "last_command_at": None, "last_state_report_at": None,
                    "active_alert_id": None, "safety_override_active": emergency,
                    "safety_override_reason": "emergency_stop" if emergency else None,
                    "telemetry_freshness": device_state.freshness(None, None, now),
                    "controller_status": "no_device", "last_command": None,
                    "running_for_s": None, "remaining_runtime_s": None, "cooldown_remaining_s": None}

        conn = get_app_connection()
        try:
            rt = conn.execute("SELECT * FROM pump_runtime WHERE device_id = ?", (device,)).fetchone()
            session = self._open_session(conn, device)
            alert = conn.execute(
                "SELECT alert_id FROM alerts WHERE device_id = ? AND status IN ('active', 'acknowledged') "
                "AND category = 'action_required' ORDER BY created_ts DESC LIMIT 1", (device,),
            ).fetchone()
            last = conn.execute(
                "SELECT * FROM pump_commands WHERE device_id = ? ORDER BY created_ts DESC LIMIT 1", (device,)
            ).fetchone()
        finally:
            conn.close()

        snapshot = device_state.get(device)
        fresh = device_state.freshness(snapshot, profile["sensor_freshness_s"] if profile else None, now)

        commanded = bool(rt["commanded_state"]) if rt else None
        reported = (None if rt is None or rt["reported_state"] is None else bool(rt["reported_state"]))
        confirmation = rt["confirmation"] if rt else UNKNOWN
        override = bool(rt["safety_override_active"]) if rt else False

        running_for = remaining = cooldown = None
        if session is not None:
            running_for = round(now - session["started_ts"], 1)
            if profile:
                remaining = round(max(0.0, profile["max_runtime_s"] - running_for), 1)
        if rt and rt["last_off_ts"] is not None and profile:
            cooldown = round(max(0.0, profile["min_off_s"] - (now - rt["last_off_ts"])), 1)

        if emergency:
            controller_status = "emergency_stop"
        elif override:
            controller_status = "safety_override"
        elif confirmation == MISMATCH:
            controller_status = "state_mismatch"
        elif confirmation in (UNCONFIRMED, UNKNOWN):
            controller_status = "unconfirmed"
        elif profile is None:
            controller_status = "no_profile"
        else:
            controller_status = "ok"

        return {
            **base,
            "commanded_state": commanded,
            "reported_state": reported,
            "is_confirmed": confirmation == CONFIRMED_STATE and commanded == reported,
            "confirmation": confirmation,
            "last_command_at": _iso(rt["commanded_ts"]) if rt else None,
            "last_state_report_at": _iso(rt["reported_ts"]) if rt else None,
            "active_alert_id": alert["alert_id"] if alert else None,
            "safety_override_active": override or emergency,
            "safety_override_reason": ("emergency_stop" if emergency else (rt["safety_override_reason"] if rt else None)),
            "telemetry_freshness": fresh,
            "controller_status": controller_status,
            "last_command": _command_dict(last, rt) if last else None,
            "device_operating_mode": rt["device_operating_mode"] if rt else None,
            "running_for_s": running_for,
            "remaining_runtime_s": remaining,
            "cooldown_remaining_s": cooldown,
        }

    def cycle_key(self, device_id: str) -> str:
        """Identity of the current watering cycle (increments each time the pump is stopped)."""
        conn = get_app_connection()
        try:
            row = conn.execute("SELECT cycle_seq FROM pump_runtime WHERE device_id = ?", (device_id,)).fetchone()
        finally:
            conn.close()
        return str(row["cycle_seq"] if row else 1)
