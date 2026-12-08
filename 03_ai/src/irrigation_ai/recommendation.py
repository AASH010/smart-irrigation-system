"""Stage 08: Recommendation Engine (plan section 10, adapted by plan change 001).

Pure function, no I/O, no pump access. It turns (a) facts the Backend rule-based layer already established and (b) AI predictions
into one recommendation. Actual threshold events are INPUTS (``start_reached`` / ``stop_reached``) computed by the Backend from
sensor readings; the AI never produces them.

Types: WATERING_REQUIRED_SOON (AI, proactive), WATERING_REQUIRED (actual start event), STOP_WATERING (actual stop event),
NO_ACTION, INSUFFICIENT_DATA. There is no STOP_WATERING_SOON in this version: no validated model exists for the stop threshold
(plan change 001 defines no stop-side task); it is listed as future work.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from irrigation_ai import DATA_SOURCE_NOTE, HORIZONS_MIN

WATERING_REQUIRED_SOON = "WATERING_REQUIRED_SOON"
WATERING_REQUIRED = "WATERING_REQUIRED"
STOP_WATERING = "STOP_WATERING"
NO_ACTION = "NO_ACTION"
INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
TYPES = (WATERING_REQUIRED_SOON, WATERING_REQUIRED, STOP_WATERING, NO_ACTION, INSUFFICIENT_DATA)
ACTUAL_EVENT_TYPES = (WATERING_REQUIRED, STOP_WATERING)

FORECAST_NOTICE = "The forecast assumes the pump will not run during the next period."
PROTOTYPE_NOTICE = "Prototype based on simulated data; not validated under real agricultural conditions."


@dataclass(frozen=True)
class EngineConfig:
    """Policy defaults (documented, not tuned on the holdout). A proactive alert needs a likely, reliable prediction."""
    soon_horizon_min: int = 30
    soon_probability: float = 0.6
    max_interval_width_min: float = 30.0      # P90 - P10 may be at most max(this, ratio * P50) for the prediction to count as reliable
    max_interval_width_ratio: float = 0.5

    def __post_init__(self) -> None:
        if self.soon_horizon_min not in HORIZONS_MIN or not 0.0 < self.soon_probability <= 1.0:
            raise ValueError("invalid recommendation policy")


@dataclass(frozen=True)
class Recommendation:
    type: str
    is_actual_event: bool
    reason_code: str
    reason: str
    reliability: str                                   # OK | LOW | NONE
    reliability_notes: tuple[str, ...] = ()
    time_to_start: dict[str, Any] | None = None        # {p10_min, p50_min, p90_min, upper_is_capped}
    watering_need_probability: dict[int, float] = field(default_factory=dict)
    moisture_forecast: dict[int, float] | None = None
    forecast_notice: str | None = None
    model_versions: dict[str, str] = field(default_factory=dict)
    data_source_note: str = DATA_SOURCE_NOTE
    prototype_notice: str = PROTOTYPE_NOTICE

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "is_actual_event": self.is_actual_event, "reason_code": self.reason_code, "reason": self.reason,
                "reliability": self.reliability, "reliability_notes": list(self.reliability_notes), "time_to_start": self.time_to_start,
                "watering_need_probability": {str(k): v for k, v in self.watering_need_probability.items()},
                "moisture_forecast": None if self.moisture_forecast is None else {str(k): v for k, v in self.moisture_forecast.items()},
                "forecast_notice": self.forecast_notice, "model_versions": dict(self.model_versions),
                "data_source_note": self.data_source_note, "prototype_notice": self.prototype_notice}


def _reliability(tts: Any, cfg: EngineConfig) -> tuple[str, tuple[str, ...]]:
    notes: list[str] = list(tts.warnings)
    width = tts.minutes_p90 - tts.minutes_p10
    if width > max(cfg.max_interval_width_min, cfg.max_interval_width_ratio * tts.minutes_p50):
        notes.append(f"uncertainty range is wide ({width:.0f} min)")
    return ("LOW" if notes else "OK"), tuple(notes)


def recommend(*, sensor_data_ok: bool, pump_on: bool, start_reached: bool, stop_reached: bool,
              time_to_start: Any | None, moisture_forecast: Any | None = None, ai_problem: str | None = None,
              ai_enabled: bool = True, early_warning_enabled: bool = True,
              config: EngineConfig = EngineConfig()) -> Recommendation:
    """``time_to_start``: ``runtime.TimeToStart`` or None. ``moisture_forecast``: ``runtime.MoistureForecast`` or None.
    ``ai_problem``: a short code when the AI could not run (unavailable, insufficient_history, error).
    ``ai_enabled`` / ``early_warning_enabled``: the user's two AI switches. AI off: only the actual-event recommendations remain.
    Early warning off: predictions are still reported but ``WATERING_REQUIRED_SOON`` is never issued."""
    versions: dict[str, str] = {}
    if time_to_start is not None and time_to_start.model_version:
        versions["time_to_start"] = time_to_start.model_version
    if moisture_forecast is not None:
        versions["moisture_forecast_no_irrigation"] = moisture_forecast.model_version
    fc = None if moisture_forecast is None else dict(moisture_forecast.moisture_pct)
    notice = None if moisture_forecast is None else FORECAST_NOTICE

    def make(type_, actual, code, reason, rel, notes=(), tts=None, probs=None):
        return Recommendation(type_, actual, code, reason, rel, tuple(notes), tts, probs or {}, fc, notice, versions)

    if not sensor_data_ok:
        return make(INSUFFICIENT_DATA, False, "sensor_data_unusable", "Sensor data is stale or invalid; no recommendation is made.", "NONE")
    if pump_on and stop_reached:
        return make(STOP_WATERING, True, "stop_threshold_reached", "Soil moisture reached the stop threshold while watering.", "OK")
    if not pump_on and start_reached:
        return make(WATERING_REQUIRED, True, "start_threshold_reached", "Soil moisture is at or below the start threshold.", "OK")
    if pump_on:
        return make(NO_ACTION, False, "watering_in_progress", "Watering is in progress.", "OK")
    if not ai_enabled:
        return make(NO_ACTION, False, "ai_disabled", "The AI is turned off by the user; only the actual start/stop notifications are active.", "NONE")
    if ai_problem or time_to_start is None:
        return make(INSUFFICIENT_DATA, False, ai_problem or "ai_unavailable", "The AI prediction is not available; the rule-based thresholds still apply.", "NONE")
    if time_to_start.status != "OK":
        return make(NO_ACTION, False, time_to_start.reason or "not_applicable", "The time-to-start prediction does not apply to the current state.", "OK")

    tts = {"p10_min": time_to_start.minutes_p10, "p50_min": time_to_start.minutes_p50, "p90_min": time_to_start.minutes_p90,
           "upper_is_capped": time_to_start.upper_is_capped}
    probs = dict(time_to_start.probability_within_min)
    reliability, notes = _reliability(time_to_start, config)
    if reliability != "OK":
        return make(INSUFFICIENT_DATA, False, "prediction_unreliable", "The prediction is not reliable enough to alert: " + "; ".join(notes) + ".", reliability, notes, tts, probs)
    p = probs[config.soon_horizon_min]
    if p >= config.soon_probability and not early_warning_enabled:
        return make(NO_ACTION, False, "early_warning_disabled", "The early warning is turned off by the user.", "OK", (), tts, probs)
    if p >= config.soon_probability:
        return make(WATERING_REQUIRED_SOON, False, "start_threshold_expected",
                    f"Soil moisture is expected to reach the start threshold in about {tts['p50_min']:.0f} min "
                    f"(range {tts['p10_min']:.0f}-{tts['p90_min']:.0f} min); probability within {config.soon_horizon_min} min: {p:.0%}.",
                    "OK", (), tts, probs)
    return make(NO_ACTION, False, "start_threshold_not_near", "The start threshold is not expected to be reached soon.", "OK", (), tts, probs)
