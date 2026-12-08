"""Forecast metrics (master plan 9.2) and a cluster bootstrap that respects the experiment structure."""

from __future__ import annotations

import numpy as np
import pandas as pd


def mae(err: np.ndarray) -> float:
    return float(np.mean(np.abs(err)))


def rmse(err: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(err))))


def bias(err: np.ndarray) -> float:
    """Mean of (prediction - actual): positive = the model over-forecasts moisture."""
    return float(np.mean(err))


def summary(actual: np.ndarray, predicted: np.ndarray) -> dict:
    err = predicted - actual
    return {"mae": round(mae(err), 4), "rmse": round(rmse(err), 4), "bias": round(bias(err), 4), "n": int(len(err))}


def cluster_bootstrap_improvement(
    err_model: np.ndarray, err_reference: np.ndarray, groups: np.ndarray, n_boot: int = 2000, seed: int = 0,
) -> dict:
    """95 % interval of the relative MAE improvement of the model over a reference, resampling whole experiments.

    Samples inside one experiment are strongly correlated, so resampling rows would give intervals that are far too narrow.
    """
    df = pd.DataFrame({"g": groups, "m": np.abs(err_model), "r": np.abs(err_reference)})
    agg = df.groupby("g").agg(m=("m", "sum"), r=("r", "sum"), n=("m", "size"))
    m, r, n = agg["m"].to_numpy(), agg["r"].to_numpy(), agg["n"].to_numpy()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(agg), size=(n_boot, len(agg)))
    mae_m = m[idx].sum(axis=1) / n[idx].sum(axis=1)
    mae_r = r[idx].sum(axis=1) / n[idx].sum(axis=1)
    rel = 1.0 - mae_m / mae_r
    lo, hi = np.percentile(rel, [2.5, 97.5])
    return {"relative_improvement": round(float(1.0 - m.sum() / r.sum()), 4),
            "ci95": [round(float(lo), 4), round(float(hi), 4)], "experiments": int(len(agg))}
