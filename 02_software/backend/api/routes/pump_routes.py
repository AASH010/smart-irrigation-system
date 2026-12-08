"""Pump control API. Every command goes through the PumpController."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse

from api.deps import get_plane, require_auth
from api.schemas import EmergencyStopRequest, PumpCommandRequest

router = APIRouter(dependencies=[Depends(require_auth)])

ALL_STATUSES = ("requested", "accepted", "published", "acknowledged", "confirmed",
                "rejected", "timed_out", "failed")


def command_http_status(result) -> int:
    """HTTP status that tells the truth about what happened."""
    if result.accepted:
        # 202: accepted and published; the pump may not have changed state yet.
        return status.HTTP_202_ACCEPTED
    if result.status == "failed":
        return status.HTTP_503_SERVICE_UNAVAILABLE  # could not reach the actuator
    return status.HTTP_409_CONFLICT                 # refused by policy/safety


@router.post(
    "/commands",
    summary="Request a pump state change",
    description=(
        "Creates a command that is validated by the Pump Controller (mode, safety limits, "
        "telemetry freshness, cooldown...). HTTP 202 means the command was published, NOT that "
        "the pump changed state: poll the command or /api/pump/status for `confirmed`. The `response_block` "
        "summarises the command as PENDING | CONFIRMED | REJECTED | TIMEOUT | FAILED; a new POST is always PENDING "
        "(or REJECTED / FAILED) until the ESP32 confirms."
    ),
)
def create_command(body: PumpCommandRequest, plane=Depends(get_plane), actor: str = Depends(require_auth)):
    result = plane.controller.request(
        body.desired_state,
        body.source,
        device_id=body.device_id,
        reason=body.reason,
        requested_by=actor,
        idempotency_key=body.idempotency_key,
    )
    command = plane.controller.get_command(result.command_id)
    plane.engine.note_user_command(result, result.device_id, actor)

    return JSONResponse(
        status_code=command_http_status(result),
        content={"result": result.to_dict(), "command": _jsonable(command),
                 "response_block": _jsonable(command.get("response_block")) if command else None},
    )


@router.get("/status", summary="Pump status (commanded vs reported vs confirmed)")
def pump_status(device_id: Optional[str] = Query(None, min_length=1, max_length=64),
                plane=Depends(get_plane)):
    return _jsonable(plane.controller.status(device_id))


@router.get("/commands", summary="Recent pump commands")
def list_commands(
    device_id: Optional[str] = Query(None, min_length=1, max_length=64),
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    plane=Depends(get_plane),
):
    if status_filter is not None and status_filter not in ALL_STATUSES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"status must be one of {list(ALL_STATUSES)}")
    commands = plane.controller.list_commands(device_id=device_id, status=status_filter, limit=limit)
    return {"count": len(commands), "commands": _jsonable(commands)}


@router.get("/commands/{command_id}", summary="Command lifecycle")
def get_command(command_id: str, plane=Depends(get_plane)):
    command = plane.controller.get_command(command_id)
    if command is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Command not found.")
    return _jsonable(command)


@router.post("/emergency-stop", summary="Emergency stop: turn OFF and block every ON request")
def emergency_stop(body: EmergencyStopRequest = EmergencyStopRequest(), plane=Depends(get_plane),
                   actor: str = Depends(require_auth)):
    results = plane.controller.emergency_stop(actor=actor, reason=body.reason)
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={"emergency_stop_active": True, "stop_commands": [r.to_dict() for r in results]},
    )


@router.post("/emergency-stop/clear", summary="Clear the emergency stop (does not start the pump)")
def clear_emergency_stop(plane=Depends(get_plane), actor: str = Depends(require_auth)):
    plane.controller.clear_emergency_stop(actor=actor)
    return {"emergency_stop_active": False}


def _jsonable(value):
    """Booleans/ints/None/str/dict/list only (no sqlite3.Row leakage)."""
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value
