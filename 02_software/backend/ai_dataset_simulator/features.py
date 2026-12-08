"""Features and targets for one experiment (plan sections 7.2 - 7.4).

Rules enforced here:
* features at time ``t`` use readings with timestamp <= t only (no future data);
* time gaps use the real timestamps; a missing reading is NEVER interpolated:
  if the needed past/future reading is not available within the tolerance,
  the feature/target is absent and the sample is skipped (primary target) or
  left blank (secondary horizons);
* profile thresholds are metadata + inputs for the threshold targets only;
  they are not model features.
This is the initial feature set; it is reviewed again in phase 05 after the pilot.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from typing import Any

from ai_dataset_simulator.matrix import DatasetConfig

META_COLUMNS = (
    "experiment_id", "scenario", "split", "timestamp", "seed", "profile_id", "profile_version",
    "moisture_start_pct", "moisture_stop_pct", "data_source",
)


def feature_columns(cfg: DatasetConfig) -> list[str]:
    cols = ["soil_moisture_pct", "soil_temperature_c", "pump_state"]
    cols += [f"moisture_change_{w}m" for w in cfg.lookbacks_min]
    cols += [f"moisture_rate_{w}m_pct_per_min" for w in cfg.lookbacks_min]
    cols += ["minutes_since_last_watering", "no_watering_in_history",
             "pump_state_duration_min", "pump_state_duration_censored"]
    return cols


def target_columns(cfg: DatasetConfig) -> list[str]:
    p = cfg.primary_horizon_min
    cols = [f"target_moisture_{h}m" for h in cfg.horizons_min]
    cols += [f"minutes_to_start_threshold_{p}m", f"label_watering_need_{p}m",
             f"minutes_to_stop_threshold_{p}m", f"label_reaches_stop_{p}m"]
    return cols


def _r(value: float) -> float:
    return round(value, 4)


def build_samples(
    readings: list[dict[str, Any]], *, start_pct: float, stop_pct: float, cfg: DatasetConfig,
) -> list[dict[str, Any]]:
    """``readings``: VALID rows of one experiment. Returns feature+target dicts (no metadata)."""
    rows = sorted(readings, key=lambda r: r["timestamp"])
    ts = [r["timestamp"] for r in rows]
    if any(b <= a for a, b in zip(ts, ts[1:])):
        raise ValueError("timestamps must be strictly increasing within an experiment")
    moist = [r["soil_moisture_pct"] for r in rows]
    pump = [bool(r["pump_state"]) for r in rows]
    n = len(rows)
    tol = cfg.tolerance_s
    primary = cfg.primary_horizon_min

    # Past-only helpers (computed left to right).
    last_on_ts: list[float | None] = []
    run_start_ts: list[int] = []
    last = None
    for i in range(n):
        if pump[i]:
            last = ts[i]
        last_on_ts.append(last)
        run_start_ts.append(ts[i] if i == 0 or pump[i] != pump[i - 1] else run_start_ts[i - 1])

    samples: list[dict[str, Any]] = []
    for i in range(n):
        t = ts[i]
        feats: dict[str, Any] = {
            "soil_moisture_pct": moist[i],
            "soil_temperature_c": rows[i]["soil_temperature_c"],
            "pump_state": int(pump[i]),
        }

        ok = True
        changes, rates = {}, {}
        for w in cfg.lookbacks_min:
            j = bisect_right(ts, t - w * 60) - 1
            if j < 0 or (t - ts[j]) > w * 60 + tol:
                ok = False
                break
            delta = moist[i] - moist[j]
            changes[w] = _r(delta)
            rates[w] = _r(delta / ((t - ts[j]) / 60.0))
        if not ok:
            continue
        for w in cfg.lookbacks_min:
            feats[f"moisture_change_{w}m"] = changes[w]
        for w in cfg.lookbacks_min:
            feats[f"moisture_rate_{w}m_pct_per_min"] = rates[w]

        if pump[i]:
            feats["minutes_since_last_watering"], feats["no_watering_in_history"] = 0.0, 0
        elif last_on_ts[i] is not None:
            feats["minutes_since_last_watering"], feats["no_watering_in_history"] = _r((t - last_on_ts[i]) / 60.0), 0
        else:  # censored: never watered since the first reading
            feats["minutes_since_last_watering"], feats["no_watering_in_history"] = _r((t - ts[0]) / 60.0), 1
        feats["pump_state_duration_min"] = _r((t - run_start_ts[i]) / 60.0)
        feats["pump_state_duration_censored"] = int(run_start_ts[i] == ts[0])

        # --- targets: strictly future readings -------------------------------
        targets: dict[str, Any] = {}
        for h in cfg.horizons_min:
            want = t + h * 60
            k = bisect_left(ts, want)
            targets[f"target_moisture_{h}m"] = moist[k] if k < n and ts[k] - want <= tol else None
        if targets[f"target_moisture_{primary}m"] is None:
            continue  # no suitable future reading: no target, no sample

        window_end = t + primary * 60
        end = bisect_right(ts, window_end)
        path = range(i, end)  # includes "now" (already at threshold -> 0 minutes)
        t_start = next((ts[k] for k in path if moist[k] <= start_pct), None)
        t_stop = next((ts[k] for k in path if moist[k] >= stop_pct), None)
        targets[f"minutes_to_start_threshold_{primary}m"] = None if t_start is None else _r((t_start - t) / 60.0)
        targets[f"label_watering_need_{primary}m"] = int(t_start is not None)
        targets[f"minutes_to_stop_threshold_{primary}m"] = None if t_stop is None else _r((t_stop - t) / 60.0)
        targets[f"label_reaches_stop_{primary}m"] = int(t_stop is not None)

        samples.append({"timestamp": t, **feats, **targets})
    return samples
