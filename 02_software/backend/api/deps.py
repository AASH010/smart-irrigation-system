"""Shared FastAPI dependencies: control-plane access and authentication."""

from __future__ import annotations

import hmac
import logging
from typing import Optional

from fastapi import Header, HTTPException, Request, status

from config import api_auth_token

logger = logging.getLogger(__name__)

_WARNED_OPEN = False


def get_plane(request: Request):
    """The control plane attached to the app (always present; may be disabled)."""
    plane = getattr(request.app.state, "plane", None)
    if plane is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The control plane is not available.",
        )
    return plane


def require_auth(
    authorization: Optional[str] = Header(None),
    x_api_key: Optional[str] = Header(None),
) -> str:
    """
    Authenticate control/configuration endpoints.

    When ``API_AUTH_TOKEN`` is set, requests must send it as
    ``Authorization: Bearer <token>`` or ``X-API-Key: <token>``. When it is
    not set the API is open (development only) and a warning is logged once.

    The returned actor name is derived from the credential, never from client
    supplied data. With a single shared token every authenticated caller is
    ``api-token``; real per-user identities need a user model (future work).
    """
    global _WARNED_OPEN

    expected = api_auth_token()

    if not expected:
        if not _WARNED_OPEN:
            logger.warning(
                "API_AUTH_TOKEN is not set: pump control and settings endpoints are UNAUTHENTICATED. "
                "Set it before exposing this API."
            )
            _WARNED_OPEN = True
        return "anonymous"

    supplied = x_api_key
    if authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()

    if not supplied or not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return "api-token"
