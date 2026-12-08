"""Models for the three tasks (plan change 001).

Task 1: quantile gradient boosting of log(1 + minutes to the start threshold) on a grid of levels. The grid is a distribution:
  P50 is the expected time, P10-P90 the uncertainty range, and P(reached within h) is read from the interpolated CDF.
Task 3: that CDF, then isotonic calibration per horizon fitted on validation experiments only.
Task 2: gradient boosting of the moisture change at +15/+30/+60 minutes with the pump staying OFF.
"""

from __future__ import annotations

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.isotonic import IsotonicRegression

from irrigation_ai import CAP_MIN, HORIZONS_MIN

QUANTILES = (0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95)
GBM = dict(max_iter=250, learning_rate=0.08, max_leaf_nodes=31, min_samples_leaf=100, l2_regularization=1.0, early_stopping=False, random_state=0)


def fit_quantile_models(X, tt_min) -> dict[float, HistGradientBoostingRegressor]:
    y = np.log1p(np.asarray(tt_min, dtype=float))
    return {q: HistGradientBoostingRegressor(loss="quantile", quantile=q, **GBM).fit(X, y) for q in QUANTILES}


def predict_quantile_times(models, X) -> np.ndarray:
    """(n, len(QUANTILES)) minutes, non-decreasing along the level axis, clipped to [0, CAP_MIN]."""
    cols = [np.expm1(models[q].predict(X)) for q in QUANTILES]
    t = np.clip(np.column_stack(cols), 0.0, CAP_MIN)
    return np.maximum.accumulate(t, axis=1)


def cdf_probability(qtimes: np.ndarray, horizon_min: float) -> np.ndarray:
    """P(time to start <= horizon) from the quantile grid: linear between (0 min, level 0), (q-times, levels), (2 x cap, level 1)."""
    levels = np.array((0.0, *QUANTILES, 1.0))
    out = np.empty(len(qtimes))
    for i, row in enumerate(qtimes):
        times = np.concatenate(([0.0], row, [2 * CAP_MIN]))
        # strictly increasing x for interpolation; ties keep the highest level at that time
        times = times + np.arange(len(times)) * 1e-9
        out[i] = np.interp(horizon_min, times, levels)
    return out


def fit_calibrators(raw_prob: dict[int, np.ndarray], reached: dict[int, np.ndarray]) -> dict[int, IsotonicRegression]:
    return {h: IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(raw_prob[h], reached[h]) for h in HORIZONS_MIN}


def fit_direct_classifiers(X, tt_min) -> dict[int, HistGradientBoostingClassifier]:
    tt = np.asarray(tt_min, dtype=float)
    return {h: HistGradientBoostingClassifier(**GBM).fit(X, (tt <= h).astype(int)) for h in HORIZONS_MIN}


def fit_moisture_model(X, current, target) -> HistGradientBoostingRegressor:
    """One horizon: learns the moisture CHANGE (target minus current moisture) with the pump staying OFF."""
    return HistGradientBoostingRegressor(loss="squared_error", **GBM).fit(X, np.asarray(target) - np.asarray(current))
