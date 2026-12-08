"""Map canonical AeroSoil telemetry to the model's exact feature vector.

Rules (plan section 6.4):
* explicit, named mapping and exact feature order - never positional guessing;
* a missing REQUIRED live input blocks the prediction; the pipeline's
  imputer is only used for inputs the training data itself mostly lacked
  (and which the contract marks optional);
* ``null`` NPK is "not available", never zero.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

from .schemas import FeatureContract, FeatureRow, MissingCriticalFeature

NAN = float("nan")


def _finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def build_feature_row(
    contract: FeatureContract,
    sensors: Mapping[str, Any],
    context: Mapping[str, Any] | None = None,
) -> FeatureRow:
    """``sensors`` uses the canonical names (``soil_moisture_pct`` ...).

    ``context`` carries operator-supplied values for inputs that the
    telemetry does not provide (``soil_humidity``, ``time``).
    """
    context = context or {}
    values: dict[str, float] = {}
    sources: dict[str, str] = {}
    notes: list[str] = []
    assumed: list[str] = []
    missing: list[str] = []

    for spec in contract.features:
        value: float | None = None

        if spec.source_type == "sensor":
            raw = _finite(sensors.get(spec.source_key))
            if not spec.include_in_inference:
                sources[spec.name] = "excluded_by_contract"
            elif raw is None:
                sources[spec.name] = "sensor_unavailable"
            else:
                value = raw
                sources[spec.name] = f"sensor:{spec.source_key}"

        elif spec.source_type == "context":
            raw = _finite(context.get(spec.source_key))
            if raw is None:
                sources[spec.name] = "context_missing"
            else:
                value = raw
                sources[spec.name] = f"operator_context:{spec.source_key}"
                assumed.append(spec.name)

        else:  # unavailable
            sources[spec.name] = "no_live_source"

        if value is None:
            if spec.required:
                missing.append(spec.name)
            values[spec.name] = NAN
            continue

        if spec.training_range:
            low, high = spec.training_range
            span = max(high - low, 1.0)
            if value < low - 0.25 * span or value > high + 0.25 * span:
                notes.append(f"{spec.name}={value:g} is far outside the training range {low:g}-{high:g}")

        values[spec.name] = value

    if missing:
        raise MissingCriticalFeature(missing)

    if assumed:
        notes.append("uses operator-supplied context for: " + ", ".join(assumed))

    return FeatureRow(values=values, sources=sources, notes=notes, assumed=assumed)
