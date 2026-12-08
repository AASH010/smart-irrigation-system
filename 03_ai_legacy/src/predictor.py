"""Run the trusted pipeline and return a typed recommendation."""

from __future__ import annotations

import math

from .model_loader import LoadedModel
from .schemas import AiError, FeatureRow, Recommendation


class WateringPredictor:
    def __init__(self, loaded: LoadedModel) -> None:
        self._loaded = loaded
        self._contract = loaded.contract

    @property
    def loaded(self) -> LoadedModel:
        return self._loaded

    def predict(self, row: FeatureRow) -> Recommendation:
        import pandas as pd  # local import keeps module import cheap

        names = self._contract.names
        frame = pd.DataFrame([[row.values[name] for name in names]], columns=names, dtype="float64")

        try:
            probabilities = self._loaded.pipeline.predict_proba(frame)[0]
        except Exception as exc:  # noqa: BLE001
            raise AiError(f"Inference failed: {type(exc).__name__}: {exc}") from exc

        index = max(range(len(probabilities)), key=lambda i: probabilities[i])
        confidence = float(probabilities[index])
        if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
            raise AiError("Model returned an invalid confidence value.")

        label = self._contract.classes[index]
        if label not in ("ON", "OFF"):
            raise AiError(f"Model returned unsupported class {label!r}.")

        return Recommendation(
            label=label,
            confidence=confidence,
            model_name=self._contract.model_name,
            model_version=f"contract-v{self._contract.contract_version}+sklearn-{self._loaded.trained_sklearn_version}",
            model_hash=self._loaded.sha256,
            trace=row.trace(),
            warnings=list(self._loaded.warnings),
        )
