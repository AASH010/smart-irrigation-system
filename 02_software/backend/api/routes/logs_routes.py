"""Unified system event log, data lineage and the reprocessed audit view."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from api.deps import require_auth
from api.schemas import LineageItem, LineagePage, LogEvent, LogPage
from services import event_log, lineage, reprocessed_log
from services import event_types as ET

router = APIRouter(dependencies=[Depends(require_auth)])

LINEAGE_NOTE = (
    "A reading is in the main dataset only when state is SAVED_TO_DATASET or REPAIR_SAVED_TO_DATASET "
    "(in_main_dataset=true). Do not infer dataset membership from the absence of a record in "
    "/api/logs/reprocessed."
)


def _ts(value: Optional[datetime]) -> Optional[float]:
    if value is None:
        return None
    if value.tzinfo is None:
        from zoneinfo import ZoneInfo
        value = value.replace(tzinfo=ZoneInfo("Africa/Cairo"))
    return value.timestamp()


@router.get("", summary="Unified system event log (newest first)", response_model=None)
def list_logs(
    start_time: Optional[datetime] = Query(None, description="Naive times are Africa/Cairo."),
    end_time: Optional[datetime] = Query(None),
    category: Optional[str] = Query(None, pattern="^(ingest|pump|alert|ai|mode|settings|system)$"),
    event_type: Optional[str] = Query(None, max_length=64),
    severity: Optional[str] = Query(None, pattern="^(debug|info|warning|error|critical)$"),
    min_severity: Optional[str] = Query(None, pattern="^(debug|info|warning|error|critical)$"),
    device_id: Optional[str] = Query(None, max_length=64),
    raw_record_id: Optional[int] = Query(None, ge=1),
    lineage_id: Optional[str] = Query(None, max_length=64),
    command_id: Optional[str] = Query(None, max_length=64),
    alert_id: Optional[str] = Query(None, max_length=64),
    correlation_id: Optional[str] = Query(None, max_length=64),
    processing_status: Optional[str] = Query(None, alias="status", max_length=64),
    cursor: Optional[int] = Query(None, ge=1),
    limit: int = Query(100, ge=1, le=500),
):
    start_ts, end_ts = _ts(start_time), _ts(end_time)
    if start_ts is not None and end_ts is not None and start_ts > end_ts:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "start_time must be earlier than or equal to end_time.")
    try:
        page = event_log.query_events(
            start_ts=start_ts, end_ts=end_ts, category=category, event_type=event_type,
            severity=severity, min_severity=min_severity, device_id=device_id,
            raw_record_id=raw_record_id, lineage_id=lineage_id, command_id=command_id,
            alert_id=alert_id, correlation_id=correlation_id, status=processing_status,
            cursor=cursor, limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

    events = [LogEvent(**event) for event in page["events"]]
    return LogPage(events=events, count=len(events), next_cursor=page["next_cursor"],
                   audit_ok=event_log.audit_health()["ok"])


@router.get("/reprocessed", summary="Repair/recovery audit (NOT the complete log)")
def reprocessed(
    status_filter: Optional[str] = Query(None, alias="status", max_length=32),
    origin: Optional[str] = Query(None, pattern="^(invalid_processor|failed_recovery)$"),
    day: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
):
    try:
        return reprocessed_log.read_reprocessed(status=status_filter, origin=origin, day=day,
                                                offset=offset, limit=limit)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.get("/lineage", summary="Explicit processing state of every incoming message", response_model=None)
def lineage_list(
    state: Optional[str] = Query(None, max_length=32),
    device_id: Optional[str] = Query(None, max_length=64),
    raw_record_id: Optional[int] = Query(None, ge=1),
    pending_only: bool = Query(False),
    cursor: Optional[str] = Query(None, max_length=128),
    limit: int = Query(100, ge=1, le=500),
):
    try:
        page = lineage.list_lineage(state=state, device_id=device_id, raw_record_id=raw_record_id,
                                    pending_only=pending_only, cursor=cursor, limit=limit)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    items = [LineageItem(**item) for item in page["items"]]
    return LineagePage(items=items, count=len(items), next_cursor=page["next_cursor"], note=LINEAGE_NOTE)


@router.get("/lineage/summary", summary="Counts per lineage state and what is still pending")
def lineage_summary():
    return {**lineage.summary(), "states": list(ET.LINEAGE_STATES), "note": LINEAGE_NOTE}


@router.get("/{event_id}", summary="One event", response_model=None)
def get_log_event(event_id: str):
    event = event_log.get_event(event_id)
    if event is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found.")
    return LogEvent(**event)
