"""Verified loading and safe inference for the plan-change-001 models.

Never sends commands. A prediction is only a number with an uncertainty range for the Backend recommendation layer.
Invalid inputs raise ``InputError`` (caller shows "no prediction"); a valid input that the task does not apply to
(pump running, threshold already reached) returns ``status != "OK"`` instead of a number.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from irrigation_ai import CAP_MIN, HORIZONS_MIN
from irrigation_ai import modeling as M
from irrigation_ai.features import MOISTURE_FEATURES, T1_FEATURES, trend_eta_min
from soil_moisture_forecaster.artifact import FLAG_FEATURES, PHYSICAL_BOUNDS, ArtifactError, InputError, verify_artifact

__all__ = ["TimeToStartModel", "NoIrrigationMoistureModel", "TimeToStart", "MoistureForecast", "InputError", "ArtifactError"]

T1_INPUTS = ["pump_state"] + [f for f in T1_FEATURES if f not in ("margin_to_start_pct", "trend_eta_min")] + ["moisture_start_pct"]


def _check(inputs: dict[str, Any], required: list[str]) -> dict[str, float]:
    row: dict[str, float] = {}
    for key in required:
        if key not in inputs:
            raise InputError(f"missing {key}")
        v = inputs[key]
        if isinstance(v, bool):
            if key not in FLAG_FEATURES:
                raise InputError(f"{key} must be a number, not a boolean")
            v = int(v)
        elif v is None or not isinstance(v, (int, float, np.integer, np.floating)) or not math.isfinite(float(v)):
            raise InputError(f"{key} is not a finite number")
        lo_hi = PHYSICAL_BOUNDS.get(key)
        if lo_hi and not lo_hi[0] <= float(v) <= lo_hi[1]:
            raise InputError(f"{key} = {v} is outside the physically possible range {list(lo_hi)}")
        if key in FLAG_FEATURES and v not in (0, 1):
            raise InputError(f"{key} must be 0 or 1")
        row[key] = float(v)
    return row


def _ranges(contract: dict, row: dict[str, float]) -> list[str]:
    return [f"{k} = {row[k]} is outside the training range" for k, (lo, hi) in contract.get("training_ranges", {}).items()
            if k in row and not lo <= row[k] <= hi]


@dataclass(frozen=True)
class TimeToStart:
    status: str                      # OK | NOT_APPLICABLE
    reason: str = ""
    minutes_p10: float | None = None
    minutes_p50: float | None = None
    minutes_p90: float | None = None
    upper_is_capped: bool = False    # True: the P90 reached the modelling cap, read it as ">= cap minutes"
    probability_within_min: dict[int, float] = field(default_factory=dict)
    trend_baseline_min: float | None = None
    model_version: str = ""
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class MoistureForecast:
    moisture_pct: dict[int, float]
    assumption: str
    model_version: str
    warnings: tuple[str, ...] = ()


class TimeToStartModel:
    def __init__(self, bundle: dict, contract: dict):
        self.q, self.cal, self.contract = bundle["quantiles"], bundle["calibrators"], contract
        self.version = contract["model_version"]

    @classmethod
    def load(cls, model_dir: Path | str, strict_sklearn: bool | None = None) -> "TimeToStartModel":
        contract = verify_artifact(model_dir, strict_sklearn=strict_sklearn)
        return cls(joblib.load(Path(model_dir) / contract["model_file"]), contract)

    def _frame(self, df: pd.DataFrame) -> pd.DataFrame:
        x = df.copy()
        x["margin_to_start_pct"] = x["soil_moisture_pct"] - x["moisture_start_pct"]
        x["trend_eta_min"] = [trend_eta_min(m, r) for m, r in zip(x["margin_to_start_pct"], x["moisture_rate_15m_pct_per_min"])]
        return x

    def predict_batch(self, df: pd.DataFrame) -> dict[str, np.ndarray]:
        """Eligible rows only (pump OFF, moisture above the start threshold). Returns quantile times and calibrated probabilities."""
        x = self._frame(df)
        qt = M.predict_quantile_times(self.q, x[T1_FEATURES])
        out = {"qtimes": qt, "p10": qt[:, 1], "p50": qt[:, 5], "p90": qt[:, 9], "trend_eta_min": x["trend_eta_min"].to_numpy()}
        for h in HORIZONS_MIN:
            out[f"prob_{h}"] = self.cal[h].predict(M.cdf_probability(qt, h))
        return out

    def predict(self, inputs: dict[str, Any]) -> TimeToStart:
        row = _check(inputs, T1_INPUTS)
        warns = _ranges(self.contract, row)
        if row["pump_state"] != 0:
            return TimeToStart("NOT_APPLICABLE", "pump_running", model_version=self.version, warnings=tuple(warns))
        if row["soil_moisture_pct"] <= row["moisture_start_pct"]:
            return TimeToStart("NOT_APPLICABLE", "threshold_already_reached", model_version=self.version, warnings=tuple(warns))
        r = self.predict_batch(pd.DataFrame([row]))
        probs = {h: round(float(r[f"prob_{h}"][0]), 4) for h in HORIZONS_MIN}
        p10, p50, p90 = (round(float(r[k][0]), 1) for k in ("p10", "p50", "p90"))
        return TimeToStart("OK", "", p10, p50, p90, p90 >= CAP_MIN - 0.5, probs, round(float(r["trend_eta_min"][0]), 1), self.version, tuple(warns))


class NoIrrigationMoistureModel:
    ASSUMPTION = "The forecast assumes the pump will not run during the forecast period."

    def __init__(self, models: dict, contract: dict):
        self.models, self.contract, self.version = models, contract, contract["model_version"]

    @classmethod
    def load(cls, model_dir: Path | str, strict_sklearn: bool | None = None) -> "NoIrrigationMoistureModel":
        contract = verify_artifact(model_dir, strict_sklearn=strict_sklearn)
        return cls(joblib.load(Path(model_dir) / contract["model_file"]), contract)

    def predict_batch(self, df: pd.DataFrame, horizon_min: int) -> np.ndarray:
        return np.clip(df["soil_moisture_pct"].to_numpy() + self.models[horizon_min].predict(df[MOISTURE_FEATURES]), 0.0, 100.0)

    def predict(self, inputs: dict[str, Any]) -> MoistureForecast:
        row = _check(inputs, ["pump_state", *MOISTURE_FEATURES])
        if row["pump_state"] != 0:
            raise InputError("the no-irrigation forecast applies only while the pump is OFF")
        row.pop("pump_state")
        frame = pd.DataFrame([row])
        out = {h: round(float(self.predict_batch(frame, h)[0]), 2) for h in HORIZONS_MIN}
        return MoistureForecast(out, self.ASSUMPTION, self.version, tuple(_ranges(self.contract, row)))
