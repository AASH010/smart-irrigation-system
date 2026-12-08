"""Plan change 001, stage 05b: targets for the new tasks, built from RAW simulator runs.

Task 1 (time to start threshold): eligible reading = pump OFF and moisture strictly above ``moisture_start_pct``.
  target = minutes until the first later reading at or below the threshold, capped at CAP_MIN (longer = ">= cap").
  A reading is dropped (censored, unknown) when the threshold is not reached AND the experiment ends before the cap.
  In the raw data the pump never starts before the threshold is reached, so the observed time is exactly the
  "pump stays OFF" time.
Task 2 (moisture, pump stays OFF): target = moisture at +h minutes, valid only if the pump is OFF at every reading from now to
  the target reading (so the target is a true no-irrigation value, in `no_irrigation` runs and in closed-loop windows without a pump start).
"""

from __future__ import annotations

import json
from bisect import bisect_left
from pathlib import Path

import numpy as np
import pandas as pd

from irrigation_ai import CAP_MIN, HORIZONS_MIN, TOLERANCE_FACTOR
from irrigation_ai.features import BASE_FEATURES, features_at, history_helpers, trend_eta_min


def _bool(s: pd.Series) -> np.ndarray:
    return s.astype(str).str.strip().str.lower().eq("true").to_numpy()


def build_frame(raw_dir: Path | str) -> pd.DataFrame:
    raw = Path(raw_dir)
    exp = pd.read_csv(raw / "experiments.csv").set_index("experiment_id")
    tel = pd.read_csv(raw / "raw_telemetry.csv", usecols=["experiment_id", "seq", "timestamp", "soil_moisture_pct", "soil_temperature_c", "pump_state", "valid"])
    tel = tel[_bool(tel["valid"])]
    out: list[dict] = []
    for eid, g in tel.groupby("experiment_id", sort=False):
        g = g.sort_values("timestamp")
        e = exp.loc[eid]
        start, stop, interval = float(e["moisture_start_pct"]), float(e["moisture_stop_pct"]), float(e["telemetry_interval_s"])
        ts = g["timestamp"].astype(float).tolist()
        moist = g["soil_moisture_pct"].astype(float).tolist()
        temp = g["soil_temperature_c"].astype(float).tolist()
        pump = _bool(g["pump_state"]).tolist()
        n, tol = len(ts), TOLERANCE_FACTOR * interval
        last_on, run_start = history_helpers(ts, pump)
        hit_idx = [-1] * n            # first index k >= i with moisture <= start
        nxt = -1
        for i in range(n - 1, -1, -1):
            if moist[i] <= start:
                nxt = i
            hit_idx[i] = nxt
        on_idx = [n + 1] * n          # first index k >= i with pump ON
        nxt = n + 1
        for i in range(n - 1, -1, -1):
            if pump[i]:
                nxt = i
            on_idx[i] = nxt
        for i in range(n):
            f = features_at(i, ts, moist, temp, pump, last_on, run_start, interval)
            if f is None:
                continue
            row = {"experiment_id": eid, "scenario": e["scenario"], "timestamp": ts[i], "seed": int(e["seed"]),
                   "moisture_start_pct": start, "moisture_stop_pct": stop, **f}
            # ---- task 1
            eligible = (not pump[i]) and moist[i] > start
            row["t1_eligible"] = int(eligible)
            tt, event = np.nan, 0
            if eligible:
                k = hit_idx[i]
                if k >= 0 and (ts[k] - ts[i]) / 60.0 <= CAP_MIN:
                    tt, event = (ts[k] - ts[i]) / 60.0, 1
                elif (ts[-1] - ts[i]) / 60.0 >= CAP_MIN:
                    tt, event = CAP_MIN, 0          # still above the threshold at the cap: ">= cap"
                # else: censored unknown -> tt stays NaN (excluded)
                margin = moist[i] - start
                row["margin_to_start_pct"] = margin
                row["trend_eta_min"] = trend_eta_min(margin, f["moisture_rate_15m_pct_per_min"])
            row["tt_min"], row["tt_event"] = tt, event
            # ---- task 2
            for h in HORIZONS_MIN:
                want = ts[i] + h * 60
                k = bisect_left(ts, want)
                ok = (not pump[i]) and k < n and ts[k] - want <= tol and on_idx[i] > k
                row[f"target_moisture_{h}m"] = moist[k] if ok else np.nan
            out.append(row)
    df = pd.DataFrame(out)
    df["margin_to_start_pct"] = df["margin_to_start_pct"].astype(float)
    return df


def assign_roles(df: pd.DataFrame, raw_dir: Path | str, *, kind: str, splits_json: Path | None = None) -> pd.DataFrame:
    """Role per experiment: fit / calibrate (validation) / holdout. Training data never touches the holdout runs."""
    ids = sorted(df["experiment_id"].unique())
    if kind == "holdout":
        role = {i: "holdout" for i in ids}
    elif splits_json is not None:
        sp = json.loads(Path(splits_json).read_text())["experiments"]
        role = {i: "validation" for i in sp["validation"]}
        role.update({i: "fit" for i in sp["train"] + sp["test"]})   # stage 05's test split was only used for the v1 model; v2 is a new version
    else:  # no_irrigation training run: last 100 experiments are the validation part
        role = {i: ("validation" if k >= len(ids) - 100 else "fit") for k, i in enumerate(ids)}
    df["role"] = df["experiment_id"].map(role)
    return df
