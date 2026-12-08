"""Stage 05: data-quality policy and the final feature/target builder.

Policy (documented in the dataset card and in ``feature_contract.json``):

* A raw reading is USED only if it passes, in this order: ``valid`` in the raw file, required fields present,
  values inside the schema ranges, not a duplicate ``(device_id, timestamp)``, and a timestamp strictly newer than
  the last accepted reading of its experiment (older / equal = stale or out of order).
* Gaps are never filled. A sample exists only when every needed past reading (lookbacks) and future reading
  (all path points) exists within ``tolerance_factor x telemetry interval`` of the wanted instant.
* Features use readings with ``timestamp <= t`` only. Targets use readings after ``t`` only.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any

# schema ranges (models.telemetry / schemas/telemetry.schema.json); duplicated on purpose so the
# preparation step can re-check raw files without trusting them.
RANGES = {
    "soil_moisture_pct": (0.0, 100.0), "soil_temperature_c": (-40.0, 80.0), "soil_ec_us_cm": (0.0, 20000.0),
    "soil_ph": (0.0, 14.0), "nitrogen_mg_kg": (0.0, 1999.0), "phosphorus_mg_kg": (0.0, 1999.0),
    "potassium_mg_kg": (0.0, 1999.0),
}
REQUIRED = ("soil_moisture_pct", "soil_temperature_c", "soil_ph")  # the other four metrics may be null

META_COLUMNS = (
    "experiment_id", "scenario", "split", "timestamp", "raw_seq", "seed", "profile_id", "profile_version",
    "moisture_start_pct", "moisture_stop_pct", "data_source", "at_or_below_start_now", "at_or_above_stop_now",
    "observation_window_min",
)


class PrepareConfigError(ValueError):
    pass


@dataclass(frozen=True)
class PrepareConfig:
    path_points_min: tuple[int, ...] = (5, 10, 15, 20, 30, 45, 60)   # future points of the moisture path
    ai_horizons_min: tuple[int, ...] = (15, 30, 60)                   # selectable ai_forecast_horizon_minutes
    lookbacks_min: tuple[int, ...] = (5, 15)
    test_fraction: float = 0.20
    val_fraction: float = 0.15
    split_seed: int | None = None            # default: the raw run's seed
    split_block_size: int = 20
    split_candidates: int = 200
    tolerance_factor: float = 1.5

    def validate(self) -> "PrepareConfig":
        if not self.path_points_min or sorted(set(self.path_points_min)) != list(self.path_points_min) \
                or self.path_points_min[0] < 1:
            raise PrepareConfigError("path_points_min must be strictly increasing positive minutes")
        if not set(self.ai_horizons_min) <= set(self.path_points_min):
            raise PrepareConfigError("every ai horizon must also be a path point")
        if not self.lookbacks_min or any(w < 1 for w in self.lookbacks_min):
            raise PrepareConfigError("lookbacks_min must contain positive minutes")
        if not (0 < self.test_fraction < 1 and 0 < self.val_fraction < 1 and self.test_fraction + self.val_fraction < 0.8):
            raise PrepareConfigError("test_fraction and val_fraction must be in (0,1) and leave at least 20% for training")
        if self.split_candidates < 1 or self.split_block_size < 3 or self.tolerance_factor < 1:
            raise PrepareConfigError("split_block_size must be >= 3 and tolerance_factor >= 1")
        return self

    @property
    def window_min(self) -> int:
        return self.path_points_min[-1]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def feature_columns(cfg: PrepareConfig) -> list[str]:
    cols = ["soil_moisture_pct", "soil_temperature_c", "pump_state"]
    cols += [f"moisture_change_{w}m" for w in cfg.lookbacks_min]
    cols += [f"moisture_rate_{w}m_pct_per_min" for w in cfg.lookbacks_min]
    cols += ["minutes_since_last_watering", "no_watering_in_history",
             "pump_state_duration_min", "pump_state_duration_censored"]
    return cols


def target_columns(cfg: PrepareConfig) -> list[str]:
    cols = [f"target_moisture_{p}m" for p in cfg.path_points_min]
    cols += ["minutes_to_start_threshold", "start_threshold_crossed",
             "minutes_to_stop_threshold", "stop_threshold_crossed"]
    cols += [f"label_watering_need_{h}m" for h in cfg.ai_horizons_min]
    return cols


def clean_readings(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Counter]:
    """Apply the reading-level quality policy to ONE experiment's raw rows (in raw order)."""
    kept: list[dict[str, Any]] = []
    dropped: Counter = Counter()
    seen: set[tuple[Any, Any]] = set()
    last_ts: int | None = None
    for row in rows:
        if not row.get("valid", True):
            dropped["rejected_by_ingestion_validation"] += 1
            continue
        if row.get("timestamp") is None or row.get("pump_state") is None \
                or any(row.get(f) is None for f in REQUIRED):
            dropped["missing_required_field"] += 1
            continue
        if any(row.get(f) is not None and not lo <= row[f] <= hi for f, (lo, hi) in RANGES.items()):
            dropped["out_of_range"] += 1
            continue
        key = (row.get("device_id"), row["timestamp"])
        if key in seen:
            dropped["duplicate"] += 1
            continue
        seen.add(key)
        if last_ts is not None and row["timestamp"] <= last_ts:
            dropped["out_of_order_or_stale"] += 1
            continue
        last_ts = row["timestamp"]
        kept.append(row)
    return kept, dropped


def _r(value: float) -> float:
    return round(value, 4)


def build_samples(
    readings: list[dict[str, Any]], *, start_pct: float, stop_pct: float, interval_s: float, cfg: PrepareConfig,
) -> tuple[list[dict[str, Any]], Counter]:
    """Cleaned, time-ordered readings of one experiment -> (samples, skipped-reason counts)."""
    ts = [r["timestamp"] for r in readings]
    if any(b <= a for a, b in zip(ts, ts[1:])):
        raise ValueError("readings must have strictly increasing timestamps (run clean_readings first)")
    moist = [r["soil_moisture_pct"] for r in readings]
    pump = [bool(r["pump_state"]) for r in readings]
    n = len(readings)
    tol = cfg.tolerance_factor * interval_s
    window_s = cfg.window_min * 60

    last_on: list[int | None] = []
    run_start: list[int] = []
    last = None
    for i in range(n):
        if pump[i]:
            last = ts[i]
        last_on.append(last)
        run_start.append(ts[i] if i == 0 or pump[i] != pump[i - 1] else run_start[i - 1])

    samples: list[dict[str, Any]] = []
    skipped: Counter = Counter()
    for i in range(n):
        t = ts[i]
        feats: dict[str, Any] = {
            "soil_moisture_pct": moist[i], "soil_temperature_c": readings[i]["soil_temperature_c"],
            "pump_state": int(pump[i]),
        }
        changes, rates, ok = {}, {}, True
        for w in cfg.lookbacks_min:
            j = bisect_right(ts, t - w * 60) - 1
            if j < 0 or (t - ts[j]) > w * 60 + tol:
                ok = False
                break
            delta = moist[i] - moist[j]
            changes[w], rates[w] = _r(delta), _r(delta / ((t - ts[j]) / 60.0))
        if not ok:
            skipped["insufficient_history"] += 1
            continue
        for w in cfg.lookbacks_min:
            feats[f"moisture_change_{w}m"] = changes[w]
        for w in cfg.lookbacks_min:
            feats[f"moisture_rate_{w}m_pct_per_min"] = rates[w]
        if pump[i]:
            feats["minutes_since_last_watering"], feats["no_watering_in_history"] = 0.0, 0
        elif last_on[i] is not None:
            feats["minutes_since_last_watering"], feats["no_watering_in_history"] = _r((t - last_on[i]) / 60.0), 0
        else:
            feats["minutes_since_last_watering"], feats["no_watering_in_history"] = _r((t - ts[0]) / 60.0), 1
        feats["pump_state_duration_min"] = _r((t - run_start[i]) / 60.0)
        feats["pump_state_duration_censored"] = int(run_start[i] == ts[0])

        targets: dict[str, Any] = {}
        for p in cfg.path_points_min:
            want = t + p * 60
            k = bisect_left(ts, want)
            if k >= n or ts[k] - want > tol:
                ok = False
                break
            targets[f"target_moisture_{p}m"] = moist[k]
        if not ok:
            skipped["missing_future_reading"] += 1
            continue

        end = bisect_right(ts, t + window_s)
        path = range(i, end)  # includes "now": already at the threshold -> 0 minutes
        t_start = next((ts[k] for k in path if moist[k] <= start_pct), None)
        t_stop = next((ts[k] for k in path if moist[k] >= stop_pct), None)
        targets["minutes_to_start_threshold"] = None if t_start is None else _r((t_start - t) / 60.0)
        targets["start_threshold_crossed"] = int(t_start is not None)
        targets["minutes_to_stop_threshold"] = None if t_stop is None else _r((t_stop - t) / 60.0)
        targets["stop_threshold_crossed"] = int(t_stop is not None)
        for h in cfg.ai_horizons_min:
            hend = bisect_right(ts, t + h * 60)
            targets[f"label_watering_need_{h}m"] = int(any(moist[k] <= start_pct for k in range(i, hend)))

        samples.append({
            "timestamp": t, "raw_seq": readings[i]["seq"],
            "at_or_below_start_now": int(moist[i] <= start_pct), "at_or_above_stop_now": int(moist[i] >= stop_pct),
            "observation_window_min": cfg.window_min, **feats, **targets,
        })
    return samples, skipped
