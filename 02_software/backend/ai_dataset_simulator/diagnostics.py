"""Distribution and coverage diagnostics for prepared samples (plan stage 04 pilot review, stage 05 checks)."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any, Iterable

SMD_WARN = 0.20          # standardized mean difference between train and another split
RATE_WARN = 0.05         # absolute difference of a label rate between train and another split
SHARE_WARN = 0.03        # absolute difference of a scenario share
BIN_MIN_SHARE = 0.01     # every 10%-wide moisture bin should hold at least this share of samples
LABEL_EXTREME = (0.03, 0.97)


def _mean_std(values: list[float]) -> tuple[float | None, float | None]:
    if not values:
        return None, None
    m = sum(values) / len(values)
    var = sum((v - m) ** 2 for v in values) / len(values)
    return round(m, 4), round(math.sqrt(var), 4)


def _smd(a: list[float], b: list[float]) -> float | None:
    if len(a) < 2 or len(b) < 2:
        return None
    ma, sa = _mean_std(a)
    mb, sb = _mean_std(b)
    pooled = math.sqrt((sa ** 2 + sb ** 2) / 2)
    return None if pooled == 0 else round(abs(ma - mb) / pooled, 4)


def moisture_bins(values: Iterable[float]) -> dict[str, int]:
    counts = Counter(min(int(v // 10), 9) for v in values)
    return {f"{b * 10}-{b * 10 + 10}": counts.get(b, 0) for b in range(10)}


def split_summary(samples: list[dict[str, Any]], experiments: list[dict[str, Any]], horizons: tuple[int, ...]) -> dict[str, Any]:
    n = len(samples)
    out: dict[str, Any] = {"experiments": len(experiments), "samples": n}
    if not n:
        return out
    moist = [s["soil_moisture_pct"] for s in samples]
    out["scenario_samples"] = dict(sorted(Counter(s["scenario"] for s in samples).items()))
    out["moisture_mean_std"] = _mean_std(moist)
    out["moisture_bins"] = moisture_bins(moist)
    out["pump_on_share"] = round(sum(s["pump_state"] for s in samples) / n, 4)
    out["at_or_below_start_now_share"] = round(sum(s["at_or_below_start_now"] for s in samples) / n, 4)
    out["label_watering_need_rate"] = {f"{h}m": round(sum(s[f"label_watering_need_{h}m"] for s in samples) / n, 4) for h in horizons}
    out["start_threshold_crossed_rate"] = round(sum(s["start_threshold_crossed"] for s in samples) / n, 4)
    out["stop_threshold_crossed_rate"] = round(sum(s["stop_threshold_crossed"] for s in samples) / n, 4)
    out["start_threshold_pct_mean_std"] = _mean_std([e["moisture_start_pct"] for e in experiments])
    out["stop_threshold_pct_mean_std"] = _mean_std([e["moisture_stop_pct"] for e in experiments])
    for key in ("evaporation_class", "gain_class", "noise_pct", "initial_pump_state"):
        out[f"experiments_by_{key}"] = dict(sorted(Counter(str(e[key]) for e in experiments).items()))
    return out


def balance_warnings(
    train: list[dict], others: dict[str, list[dict]], exp_by_split: dict[str, list[dict]], horizons: tuple[int, ...],
) -> list[str]:
    """Compare train with validation/test: they should look alike, otherwise scores will be misleading."""
    warnings: list[str] = []
    if not train:
        return ["train split is empty"]
    for name, rows in others.items():
        if not rows:
            warnings.append(f"{name} split is empty")
            continue
        for col in ("soil_moisture_pct", "soil_temperature_c", "moisture_rate_5m_pct_per_min"):
            if col in train[0]:
                d = _smd([r[col] for r in train], [r[col] for r in rows])
                if d is not None and d > SMD_WARN:
                    warnings.append(f"{name}: {col} differs from train (SMD {d} > {SMD_WARN})")
        for col in ("moisture_start_pct", "moisture_stop_pct"):
            d = _smd([e[col] for e in exp_by_split["train"]], [e[col] for e in exp_by_split[name]])
            if d is not None and d > SMD_WARN:
                warnings.append(f"{name}: experiment {col} differs from train (SMD {d} > {SMD_WARN})")
        for h in horizons:
            col = f"label_watering_need_{h}m"
            diff = abs(sum(r[col] for r in train) / len(train) - sum(r[col] for r in rows) / len(rows))
            if diff > RATE_WARN:
                warnings.append(f"{name}: {col} rate differs from train by {diff:.3f}")
        tr_share = Counter(r["scenario"] for r in train)
        ot_share = Counter(r["scenario"] for r in rows)
        for sc in set(tr_share) | set(ot_share):
            diff = abs(tr_share[sc] / len(train) - ot_share[sc] / len(rows))
            if diff > SHARE_WARN:
                warnings.append(f"{name}: scenario {sc} sample share differs from train by {diff:.3f}")
    return warnings


def coverage_flags(samples: list[dict[str, Any]], experiments: list[dict[str, Any]], horizons: tuple[int, ...]) -> list[str]:
    """Gaps in what the data covers (the stage 04 pilot review reads these)."""
    flags: list[str] = []
    n = len(samples)
    if not n:
        return ["no samples"]
    bins = moisture_bins(s["soil_moisture_pct"] for s in samples)
    for label, count in bins.items():
        if count / n < BIN_MIN_SHARE:
            flags.append(f"moisture range {label}% holds only {count / n:.2%} of samples")
    by_sc: dict[str, list[dict]] = defaultdict(list)
    for s in samples:
        by_sc[s["scenario"]].append(s)
    for sc, rows in sorted(by_sc.items()):
        for h in horizons:
            rate = sum(r[f"label_watering_need_{h}m"] for r in rows) / len(rows)
            if not LABEL_EXTREME[0] <= rate <= LABEL_EXTREME[1]:
                flags.append(f"{sc}: label_watering_need_{h}m rate {rate:.3f} is extreme")
    quiet = [e for e in experiments if not e["pump_transitions"]]
    if experiments and len(quiet) / len(experiments) > 0.05:
        flags.append(f"{len(quiet)}/{len(experiments)} experiments have no pump transition")
    no_phase = [e for e in experiments if not (e["has_drying_phase"] and e["has_watering_phase"])]
    if experiments and len(no_phase) / len(experiments) > 0.10:
        flags.append(f"{len(no_phase)}/{len(experiments)} experiments lack a drying or a watering phase")
    cens = 1 - sum(s["start_threshold_crossed"] for s in samples) / n
    if cens > 0.95:
        flags.append(f"time-to-start-threshold is censored in {cens:.1%} of samples")
    pos = sum(s["start_threshold_crossed"] for s in samples) / n
    if pos < 0.05:
        flags.append(f"start threshold is reached in only {pos:.1%} of samples")
    return flags
