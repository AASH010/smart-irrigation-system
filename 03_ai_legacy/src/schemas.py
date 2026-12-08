"""Typed values exchanged between the AI package and the backend."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


class AiError(Exception):
    """Base class for AI-package errors."""


class ModelLoadError(AiError):
    """The model artifact is missing, untrusted or malformed."""


class ModelCompatibilityError(ModelLoadError):
    """The runtime does not match what the model was trained with."""


class FeatureError(AiError):
    """The live data cannot be mapped to the model's feature contract."""


class MissingCriticalFeature(FeatureError):
    def __init__(self, names: list[str], message: str | None = None) -> None:
        self.names = list(names)
        super().__init__(message or f"Missing required model input(s): {', '.join(self.names)}")


@dataclass(frozen=True)
class FeatureSpec:
    name: str
    source_type: str  # sensor | context | unavailable
    source_key: str | None
    required: bool
    include_in_inference: bool
    unit: str
    verification: str
    training_range: tuple[float, float] | None
    note: str = ""


@dataclass(frozen=True)
class FeatureContract:
    contract_version: int
    model_name: str
    model_file: str
    model_sha256: str
    trained_sklearn_version: str
    classes: tuple[str, ...]
    confidence_semantics: str
    features: tuple[FeatureSpec, ...]

    @property
    def names(self) -> list[str]:
        return [feature.name for feature in self.features]

    def unverified(self) -> list[str]:
        return [f.name for f in self.features if f.required and f.verification.upper().startswith("UNVERIFIED")]


@dataclass
class FeatureRow:
    """Model input plus a trace of where every value came from."""

    values: dict[str, float]
    sources: dict[str, str]
    notes: list[str] = field(default_factory=list)
    assumed: list[str] = field(default_factory=list)

    def trace(self) -> dict[str, Any]:
        return {
            "features": {k: (None if (isinstance(v, float) and math.isnan(v)) else v) for k, v in self.values.items()},
            "sources": dict(self.sources),
            "notes": list(self.notes),
            "operator_context_features": list(self.assumed),
        }


@dataclass
class Recommendation:
    label: str  # "ON" | "OFF"
    confidence: float
    model_name: str
    model_version: str
    model_hash: str
    trace: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
