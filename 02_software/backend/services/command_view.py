"""Response Block: the operator-facing summary of one pump command.

The controller keeps a detailed lifecycle (``requested`` ... ``confirmed``, see :mod:`services.pump_controller`).
This module only PRESENTS it with five operator statuses; it adds no second status system and changes no state.

    lifecycle status                              command_status
    requested / accepted / published / acknowledged   PENDING     (the ESP32 has not yet confirmed the state)
    confirmed                                         CONFIRMED   (ESP32 ack or telemetry reported the desired state)
    rejected                                          REJECTED    (by the controller or by the ESP32; reason given)
    timed_out                                         TIMEOUT     (no valid confirmation within the timeout)
    failed                                            FAILED      (communication / processing failure)

Rules that follow from the project requirements:
* HTTP 202 and a broker PUBACK (``broker_confirmed``) are NEVER a reason for CONFIRMED.
* ``reported_state`` is what the device reported, never a copy of ``desired_state``.
* ``operating_mode`` is what the DEVICE reported (SIMULATION / PHYSICAL); the backend does not guess it.
"""

from __future__ import annotations

from typing import Any

PENDING, CONFIRMED, REJECTED, TIMEOUT, FAILED = "PENDING", "CONFIRMED", "REJECTED", "TIMEOUT", "FAILED"

_PRESENTATION = {
    "requested": PENDING, "accepted": PENDING, "published": PENDING, "acknowledged": PENDING,
    "confirmed": CONFIRMED, "rejected": REJECTED, "timed_out": TIMEOUT, "failed": FAILED,
}


def command_status(lifecycle_status: str) -> str:
    """Map a controller lifecycle status to the operator status (unknown values are PENDING-safe: never CONFIRMED)."""
    return _PRESENTATION.get(lifecycle_status, PENDING)


def _ms(later: float | None, earlier: float | None) -> float | None:
    if later is None or earlier is None:
        return None
    return round(max(0.0, later - earlier) * 1000.0, 1)


def _strip(reason: str | None, prefix: str) -> str | None:
    if reason and reason.startswith(prefix):
        return reason[len(prefix):]
    return reason


def _message(status: str, lifecycle: str, mode: str | None, reason: str | None, rejected_by: str | None,
             desired: bool, reported: bool | None) -> str:
    if status == CONFIRMED:
        if mode == "SIMULATION":
            return "ESP32 confirmed the simulated Pump state update."
        if mode == "PHYSICAL":
            return "ESP32 confirmed the Pump command (PHYSICAL mode: relay driven, no position feedback)."
        return "ESP32 confirmed the Pump state update."
    if status == PENDING:
        if lifecycle in ("requested", "accepted"):
            return "Command accepted. Publishing to the broker."
        if lifecycle == "acknowledged":
            return ("ESP32 acknowledged the command, but its reported state does not match the requested state "
                    "yet. Waiting for confirmation.")
        return "Command published. Waiting for ESP32 confirmation."
    if status == REJECTED:
        who = "ESP32" if rejected_by == "device" else "The controller"
        return f"{who} rejected the command: {reason or 'no reason given'}."
    if status == TIMEOUT:
        return (f"No valid confirmation from the ESP32 before the timeout ({reason or 'timeout'}). "
                "The Pump state is unknown until the device reports it.")
    return f"The command could not be completed: {reason or 'unspecified failure'}."


def build_response_block(cmd: dict[str, Any], runtime: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the Response Block from a command row (``_command_dict``) and, optionally, the device's runtime row."""
    lifecycle = cmd.get("status") or "requested"
    status = command_status(lifecycle)
    desired = bool(cmd.get("desired_state"))

    # --- reported state: the command's own ack report first, else the device's latest report; never the desired state
    reported, source, reported_at = None, None, None
    if cmd.get("reported_state") is not None:
        reported, source, reported_at = bool(cmd["reported_state"]), "ack", cmd.get("acknowledged_at")
    elif runtime and runtime.get("reported_state") is not None:
        reported, source = bool(runtime["reported_state"]), "telemetry"
        reported_at = runtime.get("reported_at")

    # --- device mode: from this command's ack, else the last mode the device reported
    mode, mode_source = cmd.get("device_operating_mode"), "ack"
    if not mode and runtime and runtime.get("device_operating_mode"):
        mode, mode_source = runtime["device_operating_mode"], "last_known"
    if not mode:
        mode, mode_source = None, "unknown"

    failure = cmd.get("failure_reason")
    rejected_by = None
    reason = None
    if status == REJECTED:
        rejected_by = "device" if cmd.get("ack_result") == "rejected" else "backend"
        reason = _strip(failure, "device_rejected:")
    elif status in (TIMEOUT, FAILED):
        reason = failure

    acknowledged = cmd.get("acknowledged_ts") is not None or cmd.get("ack_result") is not None
    return {
        "command_id": cmd.get("command_id"),
        "command_status": status,
        "lifecycle_status": lifecycle,
        "desired_state": desired,
        "reported_state": reported,
        "reported_state_source": source,
        "reported_at": reported_at,
        "device_acknowledged": bool(acknowledged),
        "device_ack_result": cmd.get("ack_result"),
        "operating_mode": mode,
        "operating_mode_source": mode_source,
        "created_at": cmd.get("created_at"),
        "published_at": cmd.get("published_at"),
        "acknowledged_at": cmd.get("acknowledged_at"),
        "confirmed_at": cmd.get("confirmed_at"),
        "reason": reason,
        "rejected_by": rejected_by,
        "message": _message(status, lifecycle, mode, reason, rejected_by, desired, reported),
        "ack_count": cmd.get("ack_count") or 0,
        "publish_attempts": cmd.get("publish_attempts") or 1,
        "latency_ms": {
            # backend only: time spent inside the publish call (waiting for the broker PUBACK). NOT device latency.
            "broker_publish": cmd.get("publish_duration_ms"),
            # backend clock only: published -> backend processed the device ack (round trip incl. device processing)
            "ack_round_trip": _ms(cmd.get("acknowledged_ts"), cmd.get("published_ts")),
            # device clock only (millis delta on the ESP32): callback entry -> ack built
            "device_processing": cmd.get("device_processing_ms"),
            "created_to_confirmed": _ms(cmd.get("confirmed_ts"), cmd.get("created_ts")),
        },
    }
