"""Shared test configuration.

* Puts the backend directory on ``sys.path`` so ``import services...`` works
  no matter where pytest is started from.
* Redirects every database / log directory to a temporary location BEFORE the
  application modules are imported, so tests can never touch real data.
* Gives every test its own application database.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_AI_SRC = Path(__file__).resolve().parents[3] / "03_ai" / "src"      # the AI package is imported by the services and by the tests
if str(_AI_SRC) not in sys.path:
    sys.path.insert(0, str(_AI_SRC))
import tempfile

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]

for _path in (BACKEND_DIR, Path(__file__).resolve().parent):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

_SESSION_TMP = Path(tempfile.mkdtemp(prefix="aerosoil_tests_"))

os.environ["TELEMETRY_DATABASE_DIR"] = str(_SESSION_TMP / "telemetry_dbs")
os.environ["RAW_TELEMETRY_DATABASE_PATH"] = str(_SESSION_TMP / "raw" / "raw_telemetry.db")
os.environ["APP_DATABASE_PATH"] = str(_SESSION_TMP / "app" / "app.db")
os.environ["EVENT_FALLBACK_DIR"] = str(_SESSION_TMP / "event_fallback")
os.environ["REPROCESSED_DIR"] = str(_SESSION_TMP / "reprocessed")
os.environ["AEROSOIL_RUNTIME"] = "disabled"
os.environ.pop("API_AUTH_TOKEN", None)


@pytest.fixture(autouse=True)
def isolated_app_database(tmp_path, monkeypatch):
    """A fresh application database and audit state for every test."""
    from database import app_database
    from services import event_log

    monkeypatch.setenv("APP_DATABASE_PATH", str(tmp_path / "app" / "app.db"))
    monkeypatch.setenv("EVENT_FALLBACK_DIR", str(tmp_path / "event_fallback"))
    monkeypatch.setenv("REPROCESSED_DIR", str(tmp_path / "reprocessed"))
    app_database.reset_initialisation_cache()
    event_log.reset_audit_state()
    yield
    app_database.reset_initialisation_cache()
