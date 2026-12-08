from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Dict, Optional

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.routes import ai_routes
from api.routes import alerts_routes
from api.routes import health_routes as health
from api.routes import logs_routes
from api.routes import pump_routes
from api.routes import settings_routes
from api.routes import telemetry_routes as telemetry
from config import cors_origins, runtime_role
from services import event_log
from services import event_types as ET

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

APP_TITLE: str = "AeroSoil API"
APP_VERSION: str = "2.0.0"
APP_DESCRIPTION: str = (
    "Backend API for **AeroSoil**, a smart irrigation and soil monitoring "
    "system. Provides telemetry, pump control through a single safety-checked "
    "controller, AUTO/MANUAL modes with Manual Assist, plant profile and "
    "settings, alerts, AI recommendations, system health and the unified "
    "event log.\n\n"
    "Pump control, settings, alerts, AI and log endpoints require "
    "`Authorization: Bearer <API_AUTH_TOKEN>` when `API_AUTH_TOKEN` is set."
)


def _build_plane():
    from services.runtime import build_control_plane

    return build_control_plane()


def make_lifespan():
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        """
        Start the runtime selected by AEROSOIL_RUNTIME.

        full      this process owns ingestion + control (unless another live
                  process already holds the lease, in which case it runs
                  command-only instead of double-ingesting).
        api       publish-only pump commands + read APIs.
        disabled  nothing starts.
        """
        plane = application.state.plane
        ingestion = None

        if plane.role != "disabled":
            def _register(callback):
                import subscriber

                subscriber.register_telemetry_observer(lambda data, ts: callback(data, ts))

            owns_control = plane.start(register_observer=_register if plane.role == "full" else None)

            if plane.role == "full" and owns_control:
                import subscriber

                ingestion = subscriber.start_ingestion()

        try:
            yield
        finally:
            if ingestion is not None:
                import subscriber

                subscriber.stop_ingestion(ingestion)
            plane.stop()

    return lifespan


def create_app(plane=None) -> FastAPI:
    """
    Application factory.

    Args:
        plane: an already built ControlPlane (tests inject one backed by an
            in-memory broker). By default one is built from the environment.

    Returns:
        A fully configured ``FastAPI`` application.
    """
    application = FastAPI(
        title=APP_TITLE,
        description=APP_DESCRIPTION,
        version=APP_VERSION,
        lifespan=make_lifespan(),
    )
    application.state.plane = plane if plane is not None else _build_plane()

    # ----------------------------------------------------------------------- #
    # Middleware
    # ----------------------------------------------------------------------- #
    # CORS origins come from CORS_ALLOWED_ORIGINS (comma separated). The
    # default "*" is for development only: set explicit frontend URLs before
    # deploying. Browsers reject wildcard origins combined with credentials, so
    # ``allow_credentials`` is intentionally left disabled (the API uses a
    # bearer token header, not cookies).
    origins = cors_origins()

    if origins == ["*"]:
        logger.warning(
            "CORS_ALLOWED_ORIGINS is not set: allowing every origin (development only)."
        )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ----------------------------------------------------------------------- #
    # Errors: unexpected failures are audited, details are never leaked.
    # ----------------------------------------------------------------------- #
    @application.exception_handler(Exception)
    async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
        event_log.record_event(
            ET.API_ERROR,
            severity="error",
            source_component="api",
            reason=f"{type(exc).__name__} on {request.method} {request.url.path}",
        )
        logger.error("Unhandled API error: %s", type(exc).__name__)
        return JSONResponse(status_code=500, content={"detail": "Internal server error."})

    # ----------------------------------------------------------------------- #
    # Routers
    # ----------------------------------------------------------------------- #
    application.include_router(health.router, prefix="/api/health", tags=["Health"])
    application.include_router(telemetry.router, prefix="/api/telemetry", tags=["Telemetry"])
    application.include_router(pump_routes.router, prefix="/api/pump", tags=["Pump"])
    application.include_router(
        settings_routes.settings_router, prefix="/api/settings", tags=["Settings"]
    )
    application.include_router(
        settings_routes.plant_router, prefix="/api/plant", tags=["Plant profile"]
    )
    application.include_router(alerts_routes.router, prefix="/api/alerts", tags=["Alerts"])
    application.include_router(ai_routes.router, prefix="/api/ai", tags=["AI"])
    application.include_router(logs_routes.router, prefix="/api/logs", tags=["Logs"])

    # ----------------------------------------------------------------------- #
    # Root endpoint
    # ----------------------------------------------------------------------- #
    @application.get(
        "/",
        response_model=Dict[str, str],
        tags=["Root"],
        summary="API root",
        description="Returns a welcome message and the current system status.",
    )
    async def root() -> Dict[str, str]:
        """Welcome endpoint confirming that the API is online."""
        return {
            "message": "Welcome to the AeroSoil API",
            "status": "online",
            "version": APP_VERSION,
            "docs": "/docs",
        }

    logger.info("%s v%s initialized (runtime=%s)", APP_TITLE, APP_VERSION, application.state.plane.role)
    return application


app: FastAPI = create_app()


if __name__ == "__main__":
    uvicorn.run(
        "api.main:app",
        host="127.0.0.1",
        port=8000,
        reload=False,
    )
