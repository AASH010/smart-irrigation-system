"""Alerts: action-required prompts (MANUAL) and notices."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse

from api.deps import get_plane, require_auth
from api.routes.pump_routes import command_http_status
from api.schemas import AlertAction
from services import alert_service as A

router = APIRouter(dependencies=[Depends(require_auth)])


@router.get(
    "",
    summary="List alerts",
    description="`status` may be an alert status (active, acknowledged, action_taken, expired, resolved, "
                "cancelled) or `open` (active + acknowledged + action_taken).",
)
def list_alerts(
    status_filter: Optional[str] = Query("open", alias="status"),
    category: Optional[str] = Query(None, pattern="^(action_required|notice)$"),
    type: Optional[str] = Query(None, alias="type"),
    device_id: Optional[str] = Query(None, min_length=1, max_length=64),
    limit: int = Query(100, ge=1, le=500),
    plane=Depends(get_plane),
):
    try:
        alerts = plane.alerts.list(status=status_filter, device_id=device_id, alert_type=type,
                                   category=category, limit=limit)
    except A.AlertError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return {"count": len(alerts), "alerts": alerts}


@router.get("/{alert_id}", summary="One alert")
def get_alert(alert_id: str, plane=Depends(get_plane)):
    alert = plane.alerts.get(alert_id)
    if alert is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert not found.")
    return alert


@router.post(
    "/{alert_id}/acknowledge",
    summary="Acknowledge (I saw it, I am handling it)",
    description="An acknowledged alert is not overridden by Manual Assist when its deadline passes.",
)
def acknowledge(alert_id: str, plane=Depends(get_plane), actor: str = Depends(require_auth)):
    try:
        return plane.alerts.acknowledge(alert_id, actor=actor)
    except A.AlertError as exc:
        code = status.HTTP_404_NOT_FOUND if "not found" in str(exc).lower() else status.HTTP_409_CONFLICT
        raise HTTPException(code, str(exc)) from exc


@router.post("/{alert_id}/action", summary="Answer the alert by commanding the pump")
def act_on_alert(alert_id: str, body: AlertAction, plane=Depends(get_plane),
                 actor: str = Depends(require_auth)):
    alert = plane.alerts.get(alert_id)
    if alert is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert not found.")
    if alert["status"] not in ("active", "acknowledged"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Alert is {alert['status']}.")
    if alert["category"] != "action_required" or alert["recommended_action"] != body.action:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"This alert asks for {alert['recommended_action']!r}, not {body.action!r}.")

    result = plane.controller.request(
        body.action == "pump_on", "USER", device_id=alert["device_id"], requested_by=actor,
        reason=f"answered alert {alert['type']}", alert_id=alert_id, correlation_id=alert_id,
    )
    plane.engine.note_user_command(result, alert["device_id"], actor)
    return JSONResponse(
        status_code=command_http_status(result),
        content={"result": result.to_dict(), "alert": plane.alerts.get(alert_id)},
    )
