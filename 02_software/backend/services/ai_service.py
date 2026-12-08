"""Backend boundary to the AI package in ``03_ai/src`` (``irrigation_ai``).

* Loads the verified models once (SHA-256 + scikit-learn version check) and keeps a short window of readings per device.
* Computes features with the SAME code as training (``irrigation_ai.features``), including the live pump history.
* Returns an :class:`Assessment` = predictions + one recommendation. It NEVER publishes pump commands and never decides:
  AUTO is rule-based in the DecisionEngine and every pump change goes through the PumpController.
* Any AI problem degrades to "no prediction" (INSUFFICIENT_DATA); it never raises into the control path.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any, Callable

from config import ai_models_dir, ai_source_dir, env_bool
from services import event_log
from services import event_types as ET
from services.device_state import TelemetrySnapshot

logger = logging.getLogger(__name__)

RELOAD_AFTER_FAILURE_S = 30.0
HISTORY_WINDOW_S = 1200          # readings kept per device (the longest lookback is 15 minutes)
HISTORY_MAX_READINGS = 2000
TIME_TO_START_DIR = ("time_to_start", "1.0.0")
MOISTURE_DIR = ("moisture_forecast_no_irrigation", "1.0.0")


def _ensure_ai_on_path(src_dir: Path) -> None:
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))


_ensure_ai_on_path(ai_source_dir())
from irrigation_ai import recommendation as R  # noqa: E402  (needs the path set above)


@dataclass
class AiPrediction:
    status: str                        # ok | unavailable | insufficient_data | error
    reason: str | None = None
    time_to_start: Any = None          # irrigation_ai.runtime.TimeToStart
    moisture_forecast: Any = None      # irrigation_ai.runtime.MoistureForecast
    features: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass
class Assessment:
    prediction: AiPrediction
    recommendation: R.Recommendation


class AiService:
    def __init__(self, *, models_dir: Path | None = None, src_dir: Path | None = None, strict_version: bool | None = None,
                 clock: Callable[[], float] = time.time, config: R.EngineConfig | None = None) -> None:
        self._models_dir = Path(models_dir) if models_dir else ai_models_dir()
        self._src_dir = Path(src_dir) if src_dir else ai_source_dir()
        self._strict = env_bool("AI_STRICT_SKLEARN_VERSION", default=True) if strict_version is None else strict_version
        self._clock = clock
        self._config = config or R.EngineConfig()
        self._lock = threading.RLock()
        self._t1 = None
        self._moisture = None
        self._runtime = None
        self._features = None
        self._last_error: str | None = None
        self._failed_at: float | None = None
        self._degraded_reason: str | None = None
        self._history: dict[str, deque] = {}
        self._pump_history: dict[str, Any] = {}

    # ------------------------------------------------------------------ loading
    def ensure_loaded(self) -> bool:
        with self._lock:
            if self._t1 is not None:
                return True
            if self._failed_at is not None and self._clock() - self._failed_at < RELOAD_AFTER_FAILURE_S:
                return False
            try:
                _ensure_ai_on_path(self._src_dir)
                from irrigation_ai import features as features_mod
                from irrigation_ai import runtime as runtime_mod
                self._runtime, self._features = runtime_mod, features_mod
                self._t1 = runtime_mod.TimeToStartModel.load(self._models_dir.joinpath(*TIME_TO_START_DIR), strict_sklearn=self._strict)
                self._moisture = runtime_mod.NoIrrigationMoistureModel.load(self._models_dir.joinpath(*MOISTURE_DIR), strict_sklearn=self._strict)
                self._last_error = None
                self._failed_at = None
                return True
            except Exception as exc:  # noqa: BLE001 - AI problems must degrade, not crash
                self._t1 = self._moisture = None
                self._last_error = f"{type(exc).__name__}: {exc}"[:400]
                self._failed_at = self._clock()
                logger.error("AI models unavailable: %s", self._last_error)
                return False

    def reset(self) -> None:
        with self._lock:
            self._t1 = self._moisture = None
            self._failed_at = None

    def readiness(self) -> tuple[bool, list[str]]:
        """Informational only: AUTO never waits for the AI."""
        ok = self.ensure_loaded()
        return ok, [] if ok else [f"model_unavailable: {self._last_error}"]

    def status(self) -> dict[str, Any]:
        loaded = self.ensure_loaded()
        info: dict[str, Any] = {
            "available": loaded, "ready_for_auto": True, "blockers": [], "last_error": self._last_error,
            "degraded_reason": self._degraded_reason, "control": "AUTO and MANUAL are rule-based; the AI only predicts and recommends.",
            "data_source_note": "Prototype trained and evaluated on simulator data; not validated under real agricultural conditions.",
            "tasks": ["time_to_start_threshold", "watering_need_probability", "moisture_forecast_pump_off"],
            "policy": {"soon_horizon_min": self._config.soon_horizon_min, "soon_probability": self._config.soon_probability},
        }
        if loaded:
            info["model_versions"] = {"time_to_start": self._t1.version, "moisture_forecast_no_irrigation": self._moisture.version}
            info["model_hashes"] = {"time_to_start": self._t1.contract["model_sha256"], "moisture_forecast_no_irrigation": self._moisture.contract["model_sha256"]}
            info["model_hash"] = self._t1.contract["model_sha256"]
        return info

    # ------------------------------------------------------------------ history
    def observe(self, snapshot: TelemetrySnapshot) -> None:
        """Remember a VALID reading (called by the DecisionEngine for every accepted reading). Never raises."""
        try:
            if snapshot.moisture is None or snapshot.temperature is None:
                return
            with self._lock:
                self.ensure_loaded()
                if self._features is None:
                    return
                buf = self._history.setdefault(snapshot.device_id, deque(maxlen=HISTORY_MAX_READINGS))
                if buf and snapshot.timestamp <= buf[-1]["timestamp"]:
                    return
                buf.append({"timestamp": float(snapshot.timestamp), "soil_moisture_pct": float(snapshot.moisture),
                            "soil_temperature_c": float(snapshot.temperature), "pump_state": bool(snapshot.pump_state)})
                while buf and buf[0]["timestamp"] < snapshot.timestamp - HISTORY_WINDOW_S:
                    buf.popleft()
                self._pump_history.setdefault(snapshot.device_id, self._features.PumpHistory()).update(float(snapshot.timestamp), bool(snapshot.pump_state))
        except Exception:  # noqa: BLE001
            logger.exception("AI history update failed")

    def _interval_s(self, buf) -> float:
        stamps = [r["timestamp"] for r in list(buf)[-11:]]
        diffs = [b - a for a, b in zip(stamps, stamps[1:]) if b > a]
        return min(300.0, max(5.0, float(median(diffs)))) if diffs else 60.0

    # ------------------------------------------------------------------ inference
    def predict(self, snapshot: TelemetrySnapshot, profile: dict, *, pump_on: bool) -> AiPrediction:
        if not self.ensure_loaded():
            return AiPrediction("unavailable", f"models unavailable: {self._last_error}")
        try:
            with self._lock:
                buf = list(self._history.get(snapshot.device_id, ()))
                hist = self._pump_history.get(snapshot.device_id)
            if snapshot.moisture is None or snapshot.temperature is None or not buf or hist is None or buf[-1]["timestamp"] != float(snapshot.timestamp):
                return AiPrediction("insufficient_data", "reading_incomplete_or_not_observed")
            feats = self._features.latest_features(buf, self._interval_s(buf), hist)
            if feats is None:
                return AiPrediction("insufficient_data", "insufficient_history")
            feats["pump_state"] = int(bool(snapshot.pump_state))
            inputs = dict(feats, moisture_start_pct=float(profile["moisture_start_pct"]))
            tts = self._t1.predict(inputs)
            forecast = None if snapshot.pump_state else self._moisture.predict(feats)
            warnings = list(tts.warnings) + (list(forecast.warnings) if forecast else [])
            return AiPrediction("ok", None, tts, forecast, feats, warnings)
        except self._runtime.InputError as exc:
            return AiPrediction("error", f"input_rejected: {exc}")
        except Exception as exc:  # noqa: BLE001
            logger.exception("AI prediction failed")
            return AiPrediction("error", f"{type(exc).__name__}: {exc}"[:300])

    def assess(self, snapshot: TelemetrySnapshot, profile: dict, *, pump_on: bool, sensor_data_ok: bool = True,
               ai_enabled: bool = True, early_warning_enabled: bool = True) -> Assessment:
        """Predictions + the recommendation for this reading. Actual threshold events are computed here from the reading and
        the Profile only because the Backend rules define them (the AI model has no part in it)."""
        start, stop = float(profile["moisture_start_pct"]), float(profile["moisture_stop_pct"])
        if not ai_enabled:                    # the user switched the AI off: no inference at all
            pred = AiPrediction("disabled", "ai_disabled")
        else:
            pred = self.predict(snapshot, profile, pump_on=pump_on) if sensor_data_ok else AiPrediction("insufficient_data", "sensor_data_unusable")
        self._track_degradation(pred)
        rec = R.recommend(
            sensor_data_ok=sensor_data_ok, pump_on=pump_on,
            start_reached=snapshot.moisture is not None and snapshot.moisture <= start,
            stop_reached=snapshot.moisture is not None and snapshot.moisture >= stop,
            time_to_start=pred.time_to_start, moisture_forecast=pred.moisture_forecast,
            ai_problem=None if pred.ok else (pred.reason or pred.status),
            ai_enabled=ai_enabled, early_warning_enabled=early_warning_enabled, config=self._config)
        return Assessment(pred, rec)

    # ------------------------------------------------------------------ degraded-state events
    def _track_degradation(self, pred: AiPrediction) -> None:
        if pred.status in ("unavailable", "error"):
            reason = pred.reason or pred.status
            if self._degraded_reason != reason:
                self._degraded_reason = reason
                event_log.record_event(ET.AI_DEGRADED, severity="warning", source_component="ai", status=pred.status, reason=reason)
        elif pred.ok and self._degraded_reason is not None:
            self._degraded_reason = None
            event_log.record_event(ET.AI_RECOVERED, source_component="ai", status="ok")
