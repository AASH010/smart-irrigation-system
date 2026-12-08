"""Feature computation shared by training and by the Backend adapter (one implementation, so no train/serve skew).

Rules (same as dataset 1.0.0, plan 7.2): features at time t use readings with timestamp <= t only; time gaps use the real
timestamps; nothing is interpolated; if a lookback reading is not available within tolerance there is no feature row.
"""

from __future__ import annotations

from bisect import bisect_right
from typing import Any, Sequence

from irrigation_ai import LOOKBACKS_MIN, TOLERANCE_FACTOR

BASE_FEATURES = [
    "soil_moisture_pct", "soil_temperature_c", "pump_state",
    "moisture_change_5m", "moisture_change_15m", "moisture_rate_5m_pct_per_min", "moisture_rate_15m_pct_per_min",
    "minutes_since_last_watering", "no_watering_in_history", "pump_state_duration_min", "pump_state_duration_censored",
]
TREND_ETA_CAP_MIN = 480.0


def _r(value: float) -> float:
    return round(value, 4)


def history_helpers(ts: Sequence[float], pump: Sequence[bool]) -> tuple[list[float | None], list[float]]:
    """Past-only helpers: timestamp of the last ON reading, and start of the current pump-state run, for every index."""
    last_on: list[float | None] = []
    run_start: list[float] = []
    last = None
    for i in range(len(ts)):
        if pump[i]:
            last = ts[i]
        last_on.append(last)
        run_start.append(ts[i] if i == 0 or pump[i] != pump[i - 1] else run_start[i - 1])
    return last_on, run_start


def pump_history_features(t: float, pump_now: bool, last_on_ts: float | None, run_start_ts: float, origin_ts: float) -> dict[str, Any]:
    """The four pump-history features. ``origin_ts`` = first reading ever observed (unknown history before it is flagged)."""
    if pump_now:
        since, never = 0.0, 0
    elif last_on_ts is not None:
        since, never = _r((t - last_on_ts) / 60.0), 0
    else:
        since, never = _r((t - origin_ts) / 60.0), 1
    return {"minutes_since_last_watering": since, "no_watering_in_history": never,
            "pump_state_duration_min": _r((t - run_start_ts) / 60.0), "pump_state_duration_censored": int(run_start_ts == origin_ts)}


class PumpHistory:
    """Incremental version of ``history_helpers`` for a live device: keeps the whole pump history in O(1) memory, so the runtime
    features equal the training features even though only the last minutes of readings are kept."""

    def __init__(self) -> None:
        self.origin_ts: float | None = None
        self.last_on_ts: float | None = None
        self.run_start_ts: float | None = None
        self._pump: bool | None = None

    def update(self, ts: float, pump: bool) -> None:
        if self.origin_ts is None:
            self.origin_ts = ts
        if self._pump is None or pump != self._pump:
            self.run_start_ts = ts
        self._pump = pump
        if pump:
            self.last_on_ts = ts

    def features(self, ts: float) -> dict[str, Any]:
        assert self.origin_ts is not None and self.run_start_ts is not None and self._pump is not None
        return pump_history_features(ts, self._pump, self.last_on_ts, self.run_start_ts, self.origin_ts)


def features_at(i: int, ts: Sequence[float], moist: Sequence[float], temp: Sequence[float], pump: Sequence[bool],
                last_on: Sequence[float | None], run_start: Sequence[float], interval_s: float) -> dict[str, Any] | None:
    """Feature row for reading ``i`` or None when a lookback reading is missing (insufficient history)."""
    t = ts[i]
    tol = TOLERANCE_FACTOR * interval_s
    changes, rates = {}, {}
    for w in LOOKBACKS_MIN:
        j = bisect_right(ts, t - w * 60) - 1
        if j < 0 or (t - ts[j]) > w * 60 + tol:
            return None
        delta = moist[i] - moist[j]
        changes[w], rates[w] = _r(delta), _r(delta / ((t - ts[j]) / 60.0))
    f: dict[str, Any] = {"soil_moisture_pct": moist[i], "soil_temperature_c": temp[i], "pump_state": int(pump[i])}
    for w in LOOKBACKS_MIN:
        f[f"moisture_change_{w}m"] = changes[w]
    for w in LOOKBACKS_MIN:
        f[f"moisture_rate_{w}m_pct_per_min"] = rates[w]
    f.update(pump_history_features(t, pump[i], last_on[i], run_start[i], ts[0]))
    return f


def latest_features(readings: Sequence[dict[str, Any]], interval_s: float, history: "PumpHistory | None" = None) -> dict[str, Any] | None:
    """Runtime entry point: ``readings`` = recent valid readings, oldest first, each with timestamp (epoch s),
    soil_moisture_pct, soil_temperature_c and pump_state. Features of the LAST reading, or None if history is too short."""
    ts = [float(r["timestamp"]) for r in readings]
    if any(b <= a for a, b in zip(ts, ts[1:])):
        raise ValueError("timestamps must be strictly increasing")
    moist = [float(r["soil_moisture_pct"]) for r in readings]
    temp = [float(r["soil_temperature_c"]) for r in readings]
    pump = [bool(r["pump_state"]) for r in readings]
    last_on, run_start = history_helpers(ts, pump)
    f = features_at(len(ts) - 1, ts, moist, temp, pump, last_on, run_start, interval_s)
    if f is not None and history is not None:      # the live pump history (since the first observed reading) replaces the window-only one
        f.update(history.features(ts[-1]))
    return f


def trend_eta_min(margin_to_start_pct: float, rate_15m_pct_per_min: float) -> float:
    """Open-loop estimate: the current 15-minute drying rate continued until the start threshold (also the stage 07 baseline)."""
    if rate_15m_pct_per_min >= -0.005:
        return TREND_ETA_CAP_MIN
    return min(TREND_ETA_CAP_MIN, max(0.0, margin_to_start_pct / -rate_15m_pct_per_min))


T1_FEATURES = [f for f in BASE_FEATURES if f != "pump_state"] + ["margin_to_start_pct", "trend_eta_min"]
MOISTURE_FEATURES = [f for f in BASE_FEATURES if f != "pump_state"]   # no thresholds: the no-irrigation physics does not depend on the profile
