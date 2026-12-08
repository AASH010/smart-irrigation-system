"""Feature sets compared in stage 06 (see the dataset's feature_contract.json for the base definitions)."""

from __future__ import annotations

import pandas as pd

BASE_FEATURES = [
    "soil_moisture_pct", "soil_temperature_c", "pump_state",
    "moisture_change_5m", "moisture_change_15m",
    "moisture_rate_5m_pct_per_min", "moisture_rate_15m_pct_per_min",
    "minutes_since_last_watering", "no_watering_in_history",
    "pump_state_duration_min", "pump_state_duration_censored",
]
MARGIN_FEATURES = ["moisture_margin_to_start_pct", "moisture_margin_to_stop_pct"]

FEATURE_SETS = {
    "A_base": BASE_FEATURES,
    "B_threshold_margins": BASE_FEATURES + MARGIN_FEATURES,
}

DEFINITIONS = {
    "moisture_margin_to_start_pct": ("%-points", "soil_moisture_pct - moisture_start_pct of the active plant profile"),
    "moisture_margin_to_stop_pct": ("%-points", "moisture_stop_pct of the active plant profile - soil_moisture_pct"),
}


def add_margins(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["moisture_margin_to_start_pct"] = out["soil_moisture_pct"] - out["moisture_start_pct"]
    out["moisture_margin_to_stop_pct"] = out["moisture_stop_pct"] - out["soil_moisture_pct"]
    return out
