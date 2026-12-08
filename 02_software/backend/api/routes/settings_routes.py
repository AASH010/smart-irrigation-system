"""Operating mode, user settings and the plant profile."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse

from api.deps import get_plane, require_auth
from api.schemas import ModeRequest, SettingsPatch
from services import settings_service
from services.mode_manager import ModeChangeRejected

settings_router = APIRouter(dependencies=[Depends(require_auth)])
plant_router = APIRouter(dependencies=[Depends(require_auth)])


def _settings_view(plane) -> dict[str, Any]:
    snapshot = settings_service.settings_snapshot()
    ready, blockers = plane.modes.auto_readiness()
    snapshot["auto_ready"] = ready
    snapshot["auto_blockers"] = blockers
    snapshot["auto_active"] = snapshot["mode"] == "AUTO" and ready
    return snapshot


@settings_router.get("", summary="Mode, Manual Assist, AI switches (with dependency state) and AUTO readiness")
def get_settings(plane=Depends(get_plane)):
    return _settings_view(plane)


@settings_router.patch("/mode", summary="Switch between AUTO and MANUAL")
def set_mode(body: ModeRequest, plane=Depends(get_plane), actor: str = Depends(require_auth)):
    try:
        result = plane.modes.switch(body.mode, actor=actor, reason=body.reason)
    except ModeChangeRejected as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"code": "auto_not_ready", "message": "AUTO cannot be enabled yet.",
                     "blockers": exc.blockers},
        )
    return {**result, "settings": _settings_view(plane)}


@settings_router.patch("", summary="Update Manual Assist and the AI switches")
def patch_settings(body: SettingsPatch, plane=Depends(get_plane), actor: str = Depends(require_auth)):
    changes: dict[str, Any] = {}
    try:
        if body.manual_assist_enabled is not None:
            changes["manual_assist_enabled"] = settings_service.set_manual_assist(
                body.manual_assist_enabled, actor=actor)
        # Order matters: the master switch is applied first, so one request may turn the AI on and set the dependent switch.
        if body.ai_enabled is not None:
            changes["ai_enabled"] = settings_service.set_ai_enabled(body.ai_enabled, actor=actor)
        if body.ai_early_warning_enabled is not None:
            changes["ai_early_warning_enabled"] = settings_service.set_ai_early_warning_enabled(
                body.ai_early_warning_enabled, actor=actor)
    except settings_service.SettingsDependencyError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"code": "setting_disabled_by_dependency", "setting": exc.setting,
                     "depends_on": exc.depends_on, "message": str(exc), "changes": changes})
    except settings_service.SettingsError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

    if not changes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "No setting was provided.")
    return {"changes": changes, "settings": _settings_view(plane)}


# ---------------------------------------------------------------------------- plant profile
@plant_router.get("/profile", summary="Active plant profile")
def get_profile():
    profile = settings_service.get_active_profile()
    if profile is None:
        return {"profile": None, "complete": False,
                "message": "No plant profile has been saved. AUTO cannot run and pump ON is refused."}
    return {"profile": profile, "complete": True}


@plant_router.put("/profile", summary="Save a new version of the plant profile")
def put_profile(payload: dict[str, Any] = Body(...), actor: str = Depends(require_auth)):
    try:
        saved = settings_service.save_profile(payload, actor=actor)
    except settings_service.ProfileValidationError as exc:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"code": "invalid_profile", "errors": exc.errors},
        )
    return {"profile": settings_service.get_active_profile(), "saved_version": saved["version"]}


@plant_router.get("/profile/history", summary="All saved versions (newest first)")
def profile_history(limit: int = Query(20, ge=1, le=200)):
    versions = settings_service.list_profile_versions(limit=limit)
    return {"count": len(versions), "versions": versions}
