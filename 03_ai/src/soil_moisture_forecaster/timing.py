"""Stage 07: Threshold Timing Error (master plan 9.2).

The model forecasts moisture at 15, 30 and 60 minutes. Together with the current reading these four points form a
piecewise-linear forecast path. The *predicted* crossing time of a plant-profile threshold is the first instant that path
reaches it; the *actual* crossing time is the first observed reading at or beyond it inside the 60-minute window
(``minutes_to_*_threshold`` of the dataset; empty = not crossed). A linear-trend baseline (current rate of change continued)
is scored the same way, so "better than the obvious trend" is measurable.

Start threshold: only samples whose pump is OFF and whose moisture is above the start threshold (a crossing downwards).
Stop threshold: only samples whose pump is ON and whose moisture is below the stop threshold (a crossing upwards).
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

WINDOW_MIN = 60.0
PATH_MIN = np.array([0.0, 15.0, 30.0, 60.0])


def first_crossing(path: np.ndarray, threshold: np.ndarray, downward: bool) -> np.ndarray:
    """Predicted minutes to the first crossing along each row's piecewise-linear path; NaN when it never crosses in 60 min.

    ``path`` has shape (n, 4): moisture at 0, 15, 30, 60 minutes.
    """
    n = len(path)
    out = np.full(n, np.nan)
    sign = 1.0 if downward else -1.0                      # downward: crossing when (value - threshold) <= 0
    gap = sign * (path - threshold[:, None])             # > 0 before the crossing
    for k in range(3):
        g0, g1 = gap[:, k], gap[:, k + 1]
        hit = np.isnan(out) & (g0 > 0) & (g1 <= 0)
        frac = np.where(hit, g0 / np.where(g0 - g1 == 0, 1, g0 - g1), 0.0)
        out = np.where(hit, PATH_MIN[k] + frac * (PATH_MIN[k + 1] - PATH_MIN[k]), out)
    out = np.where(gap[:, 0] <= 0, 0.0, out)
    return out


def trend_path(current: np.ndarray, rate_per_min: np.ndarray) -> np.ndarray:
    return np.clip(current[:, None] + rate_per_min[:, None] * PATH_MIN[None, :], 0, 100)


def _score(pred_min: np.ndarray, actual_min: np.ndarray, actual_crossed: np.ndarray) -> dict[str, Any]:
    pred_hit = ~np.isnan(pred_min)
    act = actual_crossed.astype(bool)
    tp, fp, fn, tn = int((pred_hit & act).sum()), int((pred_hit & ~act).sum()), int((~pred_hit & act).sum()), int((~pred_hit & ~act).sum())
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else (0.0 if tp + fp + fn else None)
    both = pred_hit & act
    err = pred_min[both] - actual_min[both]
    res: dict[str, Any] = {"samples": int(len(pred_min)), "actual_crossings": int(act.sum()), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
                           "precision": None if precision is None else round(precision, 4),
                           "recall": None if recall is None else round(recall, 4), "f1": None if f1 is None else round(f1, 4)}
    if both.sum():
        a = np.abs(err)
        res.update({"timing_error_n": int(both.sum()), "timing_mae_min": round(float(a.mean()), 3),
                    "timing_median_abs_min": round(float(np.median(a)), 3), "timing_p90_abs_min": round(float(np.percentile(a, 90)), 3),
                    "timing_bias_min": round(float(err.mean()), 3),
                    "within_5_min": round(float((a <= 5).mean()), 4), "within_10_min": round(float((a <= 10).mean()), 4)})
    return res


def evaluate_timing(df: pd.DataFrame, model_paths: np.ndarray) -> dict[str, Any]:
    """``df``: holdout samples; ``model_paths``: (n, 4) forecast path (current, f15, f30, f60), aligned with ``df``."""
    cur = df["soil_moisture_pct"].to_numpy()
    out: dict[str, Any] = {}
    for kind, downward, pump, col, crossed in (("start", True, 0, "minutes_to_start_threshold", "start_threshold_crossed"),
                                               ("stop", False, 1, "minutes_to_stop_threshold", "stop_threshold_crossed")):
        thr = df["moisture_start_pct" if downward else "moisture_stop_pct"].to_numpy()
        mask = (df["pump_state"].to_numpy() == pump) & ((cur > thr) if downward else (cur < thr))
        sub = df[mask]
        thr_s = thr[mask]
        actual = sub[col].to_numpy(dtype=float)
        got = sub[crossed].to_numpy() == 1
        model = first_crossing(model_paths[mask], thr_s, downward)
        trend = first_crossing(trend_path(cur[mask], sub["moisture_rate_5m_pct_per_min"].to_numpy()), thr_s, downward)
        out[kind] = {"population": f"pump {'OFF' if pump == 0 else 'ON'} and moisture {'above start' if downward else 'below stop'}",
                     "model": _score(model, actual, got), "linear_trend_baseline": _score(trend, actual, got)}
    return out
