"""Stage 07: input-robustness cases for the forecaster loader (master plan 9.1: unavailable values and invalid readings).

Every case is a deliberate corruption of one valid input row. The contract is binary: an invalid input must raise
``InputError`` (the caller then reports "no forecast"); a valid edge input must return a forecast inside 0-100.
"""

from __future__ import annotations

import math
from typing import Any, Callable

from soil_moisture_forecaster.artifact import Forecaster, InputError

VALID_ROW: dict[str, Any] = {
    "soil_moisture_pct": 48.0, "soil_temperature_c": 24.0, "pump_state": 0,
    "moisture_change_5m": -1.5, "moisture_change_15m": -4.0,
    "moisture_rate_5m_pct_per_min": -0.3, "moisture_rate_15m_pct_per_min": -0.27,
    "minutes_since_last_watering": 35.0, "no_watering_in_history": 0,
    "pump_state_duration_min": 35.0, "pump_state_duration_censored": 0,
    "moisture_start_pct": 30.0, "moisture_stop_pct": 70.0,
}
BASE_INPUTS = [k for k in VALID_ROW if k not in ("moisture_start_pct", "moisture_stop_pct")]


def _with(**changes: Any) -> dict[str, Any]:
    row = dict(VALID_ROW)
    row.update(changes)
    return row


def _without(key: str) -> dict[str, Any]:
    row = dict(VALID_ROW)
    del row[key]
    return row


def invalid_cases() -> list[tuple[str, dict[str, Any], int]]:
    """(name, inputs, horizon_min) that MUST be refused."""
    cases: list[tuple[str, dict[str, Any], int]] = []
    for key in VALID_ROW:
        cases.append((f"missing {key}", _without(key), 30))
        cases.append((f"{key} is null", _with(**{key: None}), 30))
        cases.append((f"{key} is NaN", _with(**{key: math.nan}), 30))
        cases.append((f"{key} is +inf", _with(**{key: math.inf}), 30))
        cases.append((f"{key} is a numeric string", _with(**{key: "12.5"}), 30))
    cases += [
        ("soil_moisture_pct below 0", _with(soil_moisture_pct=-0.1), 30),
        ("soil_moisture_pct above 100", _with(soil_moisture_pct=100.1), 30),
        ("start threshold equals stop threshold", _with(moisture_start_pct=50.0, moisture_stop_pct=50.0), 30),
        ("start threshold above stop threshold", _with(moisture_start_pct=60.0, moisture_stop_pct=40.0), 30),
        ("thresholds outside 0-100", _with(moisture_start_pct=-5.0, moisture_stop_pct=120.0), 30),
        ("soil_temperature_c far outside schema range (500)", _with(soil_temperature_c=500.0), 30),
        ("soil_temperature_c below schema range (-90)", _with(soil_temperature_c=-90.0), 30),
        ("pump_state not 0/1 (2)", _with(pump_state=2), 30),
        ("pump_state not 0/1 (0.5)", _with(pump_state=0.5), 30),
        ("no_watering_in_history not 0/1", _with(no_watering_in_history=3), 30),
        ("pump_state_duration_censored not 0/1", _with(pump_state_duration_censored=-1), 30),
        ("negative minutes_since_last_watering", _with(minutes_since_last_watering=-5.0), 30),
        ("negative pump_state_duration_min", _with(pump_state_duration_min=-1.0), 30),
        ("moisture_change_5m impossible (+1e6)", _with(moisture_change_5m=1e6), 30),
        ("moisture_change_15m impossible (-1e6)", _with(moisture_change_15m=-1e6), 30),
        ("moisture_rate_5m impossible (1e6)", _with(moisture_rate_5m_pct_per_min=1e6), 30),
        ("moisture change larger than 100 points", _with(moisture_change_15m=150.0), 30),
        ("soil_moisture_pct is a boolean", _with(soil_moisture_pct=True), 30),
        ("unsupported horizon 45", dict(VALID_ROW), 45),
        ("unsupported horizon 0", dict(VALID_ROW), 0),
        ("unsupported horizon -30", dict(VALID_ROW), -30),
        ("horizon is a string", dict(VALID_ROW), "30"),  # type: ignore[arg-type]
        ("horizon is None", dict(VALID_ROW), None),  # type: ignore[arg-type]
    ]
    return cases


def valid_edge_cases() -> list[tuple[str, dict[str, Any], int]]:
    """Legitimate boundary inputs that MUST produce a forecast between 0 and 100."""
    return [
        ("moisture exactly 0", _with(soil_moisture_pct=0.0), 30),
        ("moisture exactly 100", _with(soil_moisture_pct=100.0), 30),
        ("pump_state given as boolean true", _with(pump_state=True), 30),
        ("pump_state given as boolean false", _with(pump_state=False), 30),
        ("integer inputs instead of floats", _with(soil_moisture_pct=48, soil_temperature_c=24), 30),
        ("moisture sitting exactly on the start threshold", _with(soil_moisture_pct=30.0), 30),
        ("moisture sitting exactly on the stop threshold", _with(soil_moisture_pct=70.0), 30),
        ("temperature at the schema minimum (-40)", _with(soil_temperature_c=-40.0), 30),
        ("temperature at the schema maximum (80)", _with(soil_temperature_c=80.0), 30),
        ("temperature below the training range (0 C)", _with(soil_temperature_c=0.0), 30),
        ("temperature above the training range (50 C)", _with(soil_temperature_c=50.0), 30),
        ("horizon 15", dict(VALID_ROW), 15),
        ("horizon 60", dict(VALID_ROW), 60),
        ("extra unknown key is ignored", _with(soil_ph=6.5), 30),
    ]


def run(forecaster: Forecaster) -> dict[str, Any]:
    refused_ok, accepted_wrongly, details = 0, [], []
    invalid = invalid_cases()
    for name, inputs, horizon in invalid:
        try:
            forecaster.predict(inputs, horizon)  # type: ignore[arg-type]
        except InputError:
            refused_ok += 1
            details.append({"case": name, "expected": "refuse", "result": "refused"})
        except Exception as exc:  # noqa: BLE001 - any other exception type is a contract violation too
            accepted_wrongly.append(name)
            details.append({"case": name, "expected": "refuse", "result": f"wrong exception {type(exc).__name__}"})
        else:
            accepted_wrongly.append(name)
            details.append({"case": name, "expected": "refuse", "result": "FORECAST PRODUCED"})
    valid_ok, valid_failed = 0, []
    edge = valid_edge_cases()
    for name, inputs, horizon in edge:
        try:
            f = forecaster.predict(inputs, horizon)
            ok = 0.0 <= f.moisture_pct <= 100.0 and math.isfinite(f.moisture_pct)
        except Exception as exc:  # noqa: BLE001
            ok, f = False, None
            details.append({"case": name, "expected": "forecast", "result": f"raised {type(exc).__name__}: {exc}"})
            valid_failed.append(name)
            continue
        if ok:
            valid_ok += 1
            details.append({"case": name, "expected": "forecast", "result": f"forecast {f.moisture_pct}", "warnings": list(f.warnings)})
        else:
            valid_failed.append(name)
            details.append({"case": name, "expected": "forecast", "result": "forecast outside 0-100"})
    return {"invalid_cases": len(invalid), "refused_correctly": refused_ok, "accepted_wrongly": accepted_wrongly,
            "valid_edge_cases": len(edge), "valid_edge_ok": valid_ok, "valid_edge_failed": valid_failed, "details": details}
