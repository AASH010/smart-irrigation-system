"""The four candidates required by master plan stage 06.

Every learned model predicts the CHANGE in moisture over the horizon (target minus current moisture) and the forecast is
current + change; so "no change" (the persistence baseline) is the model's natural starting point.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor, HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ALGORITHMS = ("ridge", "random_forest", "gradient_boosting")


class Persistence:
    """Future moisture = the last reading."""
    kind = "persistence"

    def fit(self, X, y):  # noqa: N803
        return self

    def predict(self, X):  # noqa: N803
        return np.zeros(len(X))


def make_estimator(kind: str, params: dict[str, Any], seed: int):
    if kind == "persistence":
        return Persistence()
    if kind == "ridge":
        return make_pipeline(StandardScaler(), Ridge(**params))
    if kind == "random_forest":
        return RandomForestRegressor(random_state=seed, n_jobs=1, **params)
    if kind == "gradient_boosting":  # scikit-learn's histogram gradient boosting: the version that scales to ~500k rows
        return HistGradientBoostingRegressor(random_state=seed, **params)
    if kind == "gradient_boosting_classic":  # the classic GradientBoostingRegressor, used as a cross-check on a subsample
        return GradientBoostingRegressor(random_state=seed, **params)
    raise ValueError(f"unknown model kind {kind!r}")


# Grids are deliberately small: the aim is a reliable choice, not a leaderboard.
GRIDS: dict[str, list[dict[str, Any]]] = {
    "ridge": [{"alpha": a} for a in (0.01, 1.0, 100.0)],
    "random_forest": [{"n_estimators": 100, "min_samples_leaf": leaf, "max_features": mf, "max_depth": None}
                      for leaf in (3, 10, 30, 100) for mf in (0.6, 1.0)],
    "gradient_boosting": [{"learning_rate": lr, "max_leaf_nodes": leaves, "min_samples_leaf": leaf, "max_iter": 300,
                           "l2_regularization": 1.0, "early_stopping": True, "validation_fraction": 0.1,
                           "n_iter_no_change": 15}
                          for lr in (0.05, 0.1) for leaves in (31, 63, 127, 255) for leaf in (50, 300)],
    "gradient_boosting_classic": [{"n_estimators": 200, "max_depth": depth, "learning_rate": 0.1, "subsample": 0.7,
                                   "min_samples_leaf": 50} for depth in (4, 6)],
}
# Row stride used for training (every k-th minute of each experiment). Ridge and histogram GB use every row.
TRAIN_STRIDE = {"ridge": 1, "gradient_boosting": 1, "random_forest": 10, "gradient_boosting_classic": 10}
