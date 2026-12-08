"""AI test doubles for the API/end-to-end tests: a scripted AI that, like the real AiService, only returns predictions and a recommendation."""

from pathlib import Path

from irrigation_ai import recommendation as R
from irrigation_ai.runtime import TimeToStart
from services.ai_service import AiPrediction, Assessment

REPO_MODELS = Path(__file__).resolve().parents[3] / "03_ai" / "models"


class FakeAi:
    def __init__(self):
        self.status_value, self.p30, self.ready = "ok", 0.0, True
        self.observed = []

    def observe(self, snap):
        self.observed.append(snap.timestamp)

    def assess(self, snap, profile, *, pump_on, sensor_data_ok=True, ai_enabled=True, early_warning_enabled=True):
        tts = TimeToStart("OK", "", 18.0, 24.0, 30.0, False, {15: self.p30 / 2, 30: self.p30, 60: 1.0}, 24.0, "1.0.0") if (self.status_value == "ok" and ai_enabled) else None
        pred = AiPrediction("disabled" if not ai_enabled else self.status_value, None if tts else "scripted failure", tts)
        rec = R.recommend(sensor_data_ok=sensor_data_ok, pump_on=pump_on, start_reached=snap.moisture <= profile["moisture_start_pct"],
                          stop_reached=snap.moisture >= profile["moisture_stop_pct"], time_to_start=tts, ai_problem=None if tts else self.status_value,
                          ai_enabled=ai_enabled, early_warning_enabled=early_warning_enabled)
        return Assessment(pred, rec)

    def readiness(self):
        return self.status_value == "ok", []

    def status(self):
        return {"available": self.status_value == "ok", "ready_for_auto": True, "blockers": [], "model_hash": "abc123def456abc123",
                "model_versions": {"time_to_start": "1.0.0"}, "tasks": ["time_to_start_threshold"], "last_error": None}

    def soon(self):
        self.status_value, self.p30 = "ok", 0.9

    def fail(self, status="unavailable"):
        self.status_value = status
