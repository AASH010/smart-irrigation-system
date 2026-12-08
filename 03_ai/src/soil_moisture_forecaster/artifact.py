"""Saving, verifying and using the trained forecaster.

``joblib`` executes pickled code on load, so the artifact is loaded only if its SHA-256 equals the value recorded in
``feature_contract.json`` and the scikit-learn major.minor version matches the one used for training.
"""

from __future__ import annotations

import json
import math
import numbers
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import joblib
import pandas as pd

from soil_moisture_forecaster.data import sha256

ARTIFACT_FILE = "forecaster.joblib"
CONTRACT_FILE = "feature_contract.json"


# Physical limits (not training ranges): telemetry schema ranges, 0/1 flags, non-negative durations, and moisture changes
# that cannot exceed the 0-100 scale. A value outside them is a sensor/adapter fault, never a forecast input.
FLAG_FEATURES = ("pump_state", "no_watering_in_history", "pump_state_duration_censored")
PHYSICAL_BOUNDS = {
    "soil_moisture_pct": (0.0, 100.0), "soil_temperature_c": (-40.0, 80.0),
    "moisture_start_pct": (0.0, 100.0), "moisture_stop_pct": (0.0, 100.0),
    "moisture_change_5m": (-100.0, 100.0), "moisture_change_15m": (-100.0, 100.0),
    "moisture_rate_5m_pct_per_min": (-100.0, 100.0), "moisture_rate_15m_pct_per_min": (-100.0, 100.0),
    "minutes_since_last_watering": (0.0, 525_600.0), "pump_state_duration_min": (0.0, 525_600.0),
}


class ArtifactError(RuntimeError):
    pass


class InputError(ValueError):
    """The inputs cannot produce a trustworthy forecast; the caller must show 'no forecast', never a guess."""


def _minor(version: str) -> str:
    return ".".join(version.split(".")[:2])


def verify_artifact(model_dir: Path | str, *, strict_sklearn: bool | None = None) -> dict:
    root = Path(model_dir)
    contract_path = root / CONTRACT_FILE
    if not contract_path.is_file():
        raise ArtifactError(f"{contract_path} is missing")
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    file = root / contract["model_file"]
    if file.resolve().parent != root.resolve():
        raise ArtifactError("the model file must live inside the model directory")
    if not file.is_file() or sha256(file) != contract["model_sha256"]:
        raise ArtifactError("model file is missing or its SHA-256 does not match feature_contract.json; refusing to load it")
    if strict_sklearn is None:
        strict_sklearn = os.environ.get("AI_STRICT_SKLEARN_VERSION", "1") != "0"
    import sklearn
    if strict_sklearn and _minor(sklearn.__version__) != _minor(contract["training_environment"]["scikit_learn"]):
        raise ArtifactError(f"model was trained with scikit-learn {contract['training_environment']['scikit_learn']}, "
                            f"found {sklearn.__version__}")
    return contract


@dataclass(frozen=True)
class Forecast:
    horizon_min: int
    moisture_pct: float
    model_version: str
    warnings: tuple[str, ...] = field(default_factory=tuple)


class Forecaster:
    def __init__(self, bundle: dict, contract: dict) -> None:
        self._models = {int(h): m for h, m in bundle["models"].items()}
        self.contract = contract
        self.features: list[str] = list(bundle["feature_names"])
        self.version: str = contract["model_version"]
        self.horizons = tuple(sorted(self._models))
        self._ranges = {f["name"]: (f["training_min"], f["training_max"]) for f in contract["features"]}

    @classmethod
    def load(cls, model_dir: Path | str, *, strict_sklearn: bool | None = None) -> "Forecaster":
        contract = verify_artifact(model_dir, strict_sklearn=strict_sklearn)
        bundle = joblib.load(Path(model_dir) / contract["model_file"])
        if list(bundle["feature_names"]) != [f["name"] for f in contract["features"]]:
            raise ArtifactError("feature order in the model differs from feature_contract.json")
        return cls(bundle, contract)

    def build_row(self, inputs: dict[str, Any]) -> dict[str, float]:
        """Inputs: the contract's base features plus ``moisture_start_pct`` and ``moisture_stop_pct`` from the plant profile.

        Stage 07 hardening: besides missing/null/NaN/inf values, anything physically impossible (see ``PHYSICAL_BOUNDS``) is
        refused. The training range stays a warning only (a value can be unusual but real); a physical bound is a refusal.
        """
        row = dict(inputs)
        derived = ("moisture_margin_to_start_pct", "moisture_margin_to_stop_pct")
        required = ["moisture_start_pct", "moisture_stop_pct", "soil_moisture_pct",
                    *[f for f in self.features if f not in derived]]
        for key in required:
            if key not in row:
                raise InputError(f"missing {key}")
        for key in required:
            value = row[key]
            if isinstance(value, bool):
                if key not in FLAG_FEATURES:
                    raise InputError(f"{key} must be a number, not a boolean")
                row[key] = int(value)
                continue
            if value is None or not isinstance(value, numbers.Real) or not math.isfinite(value):
                raise InputError(f"{key} is not a finite number")
        for key, (lo, hi) in PHYSICAL_BOUNDS.items():
            if key in row and not lo <= row[key] <= hi:
                raise InputError(f"{key} = {row[key]} is outside the physically possible range [{lo}, {hi}]")
        for key in FLAG_FEATURES:
            if key in row and row[key] not in (0, 1):
                raise InputError(f"{key} must be 0 or 1")
        if not row["moisture_start_pct"] < row["moisture_stop_pct"]:
            raise InputError("moisture_stop_pct must be above moisture_start_pct")
        row["moisture_margin_to_start_pct"] = row["soil_moisture_pct"] - row["moisture_start_pct"]
        row["moisture_margin_to_stop_pct"] = row["moisture_stop_pct"] - row["soil_moisture_pct"]
        return {f: float(row[f]) for f in self.features}

    def predict(self, inputs: dict[str, Any], horizon_min: int) -> Forecast:
        if isinstance(horizon_min, bool) or horizon_min not in self._models:
            raise InputError(f"horizon must be one of {list(self.horizons)} minutes")
        row = self.build_row(inputs)
        warnings = tuple(f"{f} = {v:.4g} is outside the training range [{lo:.4g}, {hi:.4g}]"
                         for f, v in row.items() for lo, hi in [self._ranges[f]] if not lo <= v <= hi)
        delta = float(self._models[horizon_min].predict(pd.DataFrame([row], columns=self.features))[0])
        value = min(100.0, max(0.0, row["soil_moisture_pct"] + delta))
        return Forecast(horizon_min, round(value, 3), self.version, warnings)
