"""AI predictions and recommendations. Advisory only: AUTO and MANUAL control are rule-based (plan change 001)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse

from api.deps import get_plane, require_auth
from api.schemas import RecommendationResponse
from services import ai_recommendations, settings_service
from services.decision_engine import EngineError

router = APIRouter(dependencies=[Depends(require_auth)])

_ENGINE_HTTP = {
    "not_found": status.HTTP_404_NOT_FOUND,
    "already_answered": status.HTTP_409_CONFLICT,
    "recommendation_stale": status.HTTP_409_CONFLICT,
    "not_actionable": status.HTTP_409_CONFLICT,
    "invalid_response": status.HTTP_422_UNPROCESSABLE_CONTENT,
}


@router.get("/status", summary="AI model status (AUTO does not depend on it)")
def ai_status(plane=Depends(get_plane)):
    return {**plane.ai.status(), "settings": settings_service.ai_settings_view()}


@router.get("/recommendation", summary="Latest recommendation")
def latest_recommendation(device_id: Optional[str] = Query(None, min_length=1, max_length=64)):
    rec = ai_recommendations.latest(device_id)
    if rec is None:
        return {"recommendation": None, "message": "No recommendation has been produced yet."}
    return {"recommendation": rec}


@router.get("/recommendations", summary="Recent recommendations")
def recent_recommendations(
    device_id: Optional[str] = Query(None, min_length=1, max_length=64),
    limit: int = Query(50, ge=1, le=200),
):
    items = ai_recommendations.list_recent(device_id=device_id, limit=limit)
    return {"count": len(items), "recommendations": items}


@router.post("/recommendations/{recommendation_id}/respond",
             summary="Accept or reject a recommendation (MANUAL workflow)")
def respond(recommendation_id: str, body: RecommendationResponse, plane=Depends(get_plane),
            actor: str = Depends(require_auth)):
    try:
        return plane.engine.respond_to_recommendation(recommendation_id, body.response, actor=actor)
    except EngineError as exc:
        return JSONResponse(status_code=_ENGINE_HTTP.get(exc.code, status.HTTP_400_BAD_REQUEST),
                            content={"code": exc.code, "message": str(exc)})


@router.get("/forecast", summary="Latest time-to-start, watering-need probabilities, no-irrigation moisture forecast and recommendation")
def forecast(plane=Depends(get_plane), device_id: Optional[str] = Query(None, min_length=1, max_length=64)):
    if not settings_service.ai_enabled():
        return {"forecast": None, "ai_enabled": False, "message": "The AI is turned off in the settings."}
    view = plane.engine.ai_view(device_id)
    if view is None:
        return {"forecast": None, "message": "No assessment has been produced yet."}
    return {"forecast": view,
            "notices": {"moisture_forecast": view["recommendation"]["forecast_notice"],
                        "prototype": view["recommendation"]["prototype_notice"]}}
