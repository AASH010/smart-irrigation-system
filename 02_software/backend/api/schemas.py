"""Request/response schemas for the control-plane API."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PumpCommandRequest(StrictRequest):
    desired_state: StrictBool = Field(..., description="true = pump ON, false = pump OFF")
    source: Literal["USER", "SIMULATOR"] = Field(
        "USER",
        description="Only USER (and SIMULATOR in development) can be requested through the API. "
        "AUTO, MANUAL_ASSIST and SAFETY are set internally.",
    )
    reason: Optional[str] = Field(None, max_length=200)
    idempotency_key: Optional[str] = Field(
        None, min_length=1, max_length=100,
        description="Repeating a request with the same key returns the original command.",
    )
    device_id: Optional[str] = Field(None, min_length=1, max_length=64)


class EmergencyStopRequest(StrictRequest):
    reason: Optional[str] = Field(None, max_length=200)


class ModeRequest(StrictRequest):
    mode: Literal["AUTO", "MANUAL"]
    reason: Optional[str] = Field(None, max_length=200)


class SettingsPatch(StrictRequest):
    manual_assist_enabled: Optional[StrictBool] = None
    ai_enabled: Optional[StrictBool] = None
    ai_early_warning_enabled: Optional[StrictBool] = None


class AlertAction(StrictRequest):
    action: Literal["pump_on", "pump_off"]


class RecommendationResponse(StrictRequest):
    response: Literal["accept", "reject"]


class LogEvent(BaseModel):
    event_id: str
    seq: int
    event_type: str
    category: str
    occurred_at: str
    severity: str
    source_component: str
    correlation_id: Optional[str] = None
    device_id: Optional[str] = None
    user_id: Optional[str] = None
    status: Optional[str] = None
    reason: Optional[str] = None
    details: Optional[Any] = None
    raw_record_id: Optional[int] = None
    lineage_id: Optional[str] = None
    telemetry_row_ref: Optional[str] = None
    command_id: Optional[str] = None
    alert_id: Optional[str] = None
    recommendation_id: Optional[str] = None


class LogPage(BaseModel):
    events: list[LogEvent] = Field(default_factory=list)
    count: int
    next_cursor: Optional[int] = None
    audit_ok: bool = True


class LineageItem(BaseModel):
    lineage_id: str
    raw_record_id: Optional[int] = None
    topic: Optional[str] = None
    received_at: str
    state: str
    reason: Optional[str] = None
    device_id: Optional[str] = None
    telemetry_timestamp: Optional[int] = None
    primary_row_id: Optional[int] = None
    primary_database_file: Optional[str] = None
    updated_at: str
    in_main_dataset: bool
    is_final: bool


class LineagePage(BaseModel):
    items: list[LineageItem] = Field(default_factory=list)
    count: int
    next_cursor: Optional[str] = None
    note: str
