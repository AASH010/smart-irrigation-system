"""Stage 07b: evaluation of the plan-change-001 models on independent holdout runs (never used for fitting or calibration).

Holdouts: raw-stage07-holdout-500exp-seed77070 (closed-loop scenarios) and raw-noirrigation-holdout-150exp-seed77071.
The criteria below were written before the holdout numbers were looked at.
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from irrigation_ai import CAP_MIN, HORIZONS_MIN
from irrigation_ai.features import MOISTURE_FEATURES, T1_FEATURES
from irrigation_ai.runtime import InputError, NoIrrigationMoistureModel, TimeToStartModel, T1_INPUTS
from soil_moisture_forecaster.metrics import cluster_bootstrap_improvement, summary

CRITERIA = {
    "t1_interval_coverage": "the P10-P90 range contains the true time in 72-88 % of eligible holdout samples (nominal 80 %)",
    "t1_point_vs_baseline": "P50 mean absolute error is not above the best linear-trend baseline, overall and for true times below 60 minutes",
    "t1_no_weak_stratum": "in every stratum with at least 200 samples the P50 error is not above the best baseline",
    "t3_calibration": "expected calibration error (10 bins) is at most 0.03 for the 15, 30 and 60 minute probabilities",
    "t3_brier_vs_baseline": "Brier score of every horizon is below the Brier score of the best trend-baseline yes/no prediction",
    "t3_derived_vs_direct": "the probabilities derived from the time distribution have a Brier score within 10 % of an independent direct classifier (otherwise the direct classifier is preferred)",
    "m_improvement": "no-irrigation moisture forecast: 95 % interval of the MAE improvement over persistence is above 10 % at every horizon (no_irrigation holdout)",
    "m_vs_trend": "no-irrigation moisture forecast MAE is not above the linear-trend extrapolation at any horizon",
    "m_bias": "absolute bias is below 0.5 moisture points at every horizon",
    "m_no_weak_stratum": "in every stratum with at least 200 samples the forecast beats persistence, and its absolute bias is below 1.0",
    "m_closed_loop_windows": "on closed-loop windows without a pump start the forecast also beats persistence at every horizon",
    "input_robustness": "every invalid input is refused with InputError; inapplicable states return NOT_APPLICABLE and never a number",
}
MIN_STRATUM = 200


def _ece(p: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    b = np.minimum((p * bins).astype(int), bins - 1)
    return float(sum((b == k).mean() * abs(p[b == k].mean() - y[b == k].mean()) for k in range(bins) if (b == k).any()))


def _reliability(p, y, bins=10):
    b = np.minimum((p * bins).astype(int), bins - 1)
    return [{"bin": f"{k / bins:.1f}-{(k + 1) / bins:.1f}", "n": int((b == k).sum()), "mean_predicted": round(float(p[b == k].mean()), 4),
             "observed": round(float(y[b == k].mean()), 4)} for k in range(bins) if (b == k).any()]


def _load(root: Path):
    v2 = root / "data" / "datasets" / "v2"
    parts = []
    for name, raw in (("holdout_closed", "raw-stage07-holdout-500exp-seed77070"), ("holdout_noirr", "raw-noirrigation-holdout-150exp-seed77071")):
        df = pd.read_pickle(v2 / f"{name}.pkl.gz")
        exp = pd.read_csv(root / "data" / "datasets" / raw / "experiments.csv", usecols=["experiment_id", "evaporation_class", "gain_class", "noise_pct"])
        parts.append(df.merge(exp, on="experiment_id", how="left"))
    return pd.concat(parts, ignore_index=True)


def _strata_t1(d: pd.DataFrame) -> dict[str, dict[str, np.ndarray]]:
    m, s, t = d["soil_moisture_pct"], d["moisture_start_pct"], d["soil_temperature_c"]
    return {
        "scenario": {k: (d["scenario"] == k).to_numpy() for k in sorted(d["scenario"].unique())},
        "evaporation_class": {k: (d["evaporation_class"] == k).to_numpy() for k in ("slow", "medium", "fast")},
        "sensor_noise_pct": {str(k): np.isclose(d["noise_pct"], k) for k in sorted(d["noise_pct"].unique())},
        "profile_start_threshold": {"<25": (s < 25).to_numpy(), "25-40": ((s >= 25) & (s < 40)).to_numpy(), ">=40": (s >= 40).to_numpy()},
        "moisture_band": {"<35": (m < 35).to_numpy(), "35-60": ((m >= 35) & (m < 60)).to_numpy(), ">=60": (m >= 60).to_numpy()},
        "soil_temperature_c": {"<15": (t < 15).to_numpy(), "15-25": ((t >= 15) & (t < 25)).to_numpy(), "25-35": ((t >= 25) & (t < 35)).to_numpy(), ">=35": (t >= 35).to_numpy()},
        "recently_watered": {"<=15min": ((d["no_watering_in_history"] == 0) & (d["minutes_since_last_watering"] <= 15)).to_numpy(),
                             ">15min_or_never": ~((d["no_watering_in_history"] == 0) & (d["minutes_since_last_watering"] <= 15)).to_numpy()},
        "true_time_to_start": {"<30": (d["tt_min"] < 30).to_numpy(), "30-120": ((d["tt_min"] >= 30) & (d["tt_min"] < 120)).to_numpy(), ">=120": (d["tt_min"] >= 120).to_numpy()},
    }


def robustness(t1: TimeToStartModel, mm: NoIrrigationMoistureModel) -> dict:
    base = dict(soil_moisture_pct=48.0, soil_temperature_c=24.0, pump_state=0, moisture_change_5m=-1.5, moisture_change_15m=-4.5,
                moisture_rate_5m_pct_per_min=-0.3, moisture_rate_15m_pct_per_min=-0.3, minutes_since_last_watering=60.0,
                no_watering_in_history=0, pump_state_duration_min=60.0, pump_state_duration_censored=0, moisture_start_pct=30.0)
    bad: list[tuple[str, dict]] = []
    for k in base:
        bad += [(f"missing {k}", {x: v for x, v in base.items() if x != k}), (f"{k} null", dict(base, **{k: None})), (f"{k} NaN", dict(base, **{k: math.nan})),
                (f"{k} inf", dict(base, **{k: math.inf})), (f"{k} string", dict(base, **{k: "5"}))]
    bad += [("moisture 101", dict(base, soil_moisture_pct=101.0)), ("temperature 500", dict(base, soil_temperature_c=500.0)), ("pump_state 2", dict(base, pump_state=2)),
            ("negative duration", dict(base, pump_state_duration_min=-1.0)), ("impossible change", dict(base, moisture_change_15m=1e6)), ("boolean moisture", dict(base, soil_moisture_pct=True))]
    fails, n = [], 0
    for name, row in bad:
        for model_name, fn in (("t1", t1.predict), ("moisture", mm.predict)):
            if model_name == "moisture" and name.endswith(" moisture_start_pct") or name.startswith("missing moisture_start") or name.startswith("moisture_start"):
                continue
            n += 1
            try:
                fn(row)
                fails.append(f"{model_name}: {name}")
            except InputError:
                pass
    na = {"pump running": t1.predict(dict(base, pump_state=1)), "threshold reached": t1.predict(dict(base, soil_moisture_pct=30.0)), "below threshold": t1.predict(dict(base, soil_moisture_pct=12.0))}
    na_ok = all(r.status == "NOT_APPLICABLE" and r.minutes_p50 is None and not r.probability_within_min for r in na.values())
    return {"invalid_cases_run": n, "wrongly_accepted": fails, "not_applicable_cases_ok": na_ok}


def evaluate(root: Path) -> dict:
    t1 = TimeToStartModel.load(root / "models" / "time_to_start" / "1.0.0")
    mm = NoIrrigationMoistureModel.load(root / "models" / "moisture_forecast_no_irrigation" / "1.0.0")
    direct = joblib.load(root / "work" / "t1_bundle.joblib")["direct"] if (root / "work" / "t1_bundle.joblib").exists() else None
    df = _load(root)
    checks = {k: True for k in CRITERIA}
    rep: dict = {"time_to_start_model": t1.version, "moisture_model": mm.version, "criteria": CRITERIA,
                 "holdout": {"closed_loop_experiments": int(df[df.scenario != "no_irrigation"].experiment_id.nunique()),
                             "no_irrigation_experiments": int(df[df.scenario == "no_irrigation"].experiment_id.nunique()), "readings": int(len(df))}}

    # ------------------------------------------------------------------ task 1 and 3
    e = df[(df.t1_eligible == 1) & df.tt_min.notna()].reset_index(drop=True)
    rep["task1_population"] = {"eligible_samples": int(len(e)), "dropped_as_censored_unknown": int(((df.t1_eligible == 1) & df.tt_min.isna()).sum()),
                               "share_at_cap": round(float((e.tt_min >= CAP_MIN).mean()), 4)}
    r = t1.predict_batch(e)
    tt = e.tt_min.to_numpy()
    eta15 = np.minimum(e.trend_eta_min.to_numpy(), CAP_MIN)
    rate5 = e.moisture_rate_5m_pct_per_min.to_numpy()
    eta5 = np.where(rate5 < -0.005, np.minimum(CAP_MIN, e.margin_to_start_pct.to_numpy() / np.maximum(-rate5, 1e-9)), CAP_MIN)
    base = {"trend_15m_rate": eta15, "trend_5m_rate": eta5}
    best_name = min(base, key=lambda k: np.abs(base[k] - tt).mean())
    best = base[best_name]
    err_m, err_b = np.abs(r["p50"] - tt), np.abs(best - tt)
    t1r: dict = {"best_baseline": best_name, "p50_mae": round(float(err_m.mean()), 3), "baseline_mae": {k: round(float(np.abs(v - tt).mean()), 3) for k, v in base.items()},
                 "p50_median_abs_error": round(float(np.median(err_m)), 3)}
    for lo, hi in ((0, 30), (0, 60), (0, 120), (0, 241)):
        m = (tt >= lo) & (tt < hi)
        t1r[f"p50_mae_true_{lo}_{hi}"] = {"model": round(float(err_m[m].mean()), 3), "baseline": round(float(err_b[m].mean()), 3), "n": int(m.sum())}
    t1r["improvement_vs_best_baseline"] = cluster_bootstrap_improvement(err_m, err_b, e.experiment_id.to_numpy())
    cov = float(((tt >= r["p10"]) & (tt <= r["p90"])).mean())
    t1r["p10_p90_coverage"] = round(cov, 4)
    t1r["mean_interval_width_min"] = round(float((r["p90"] - r["p10"]).mean()), 2)
    if not 0.72 <= cov <= 0.88:
        checks["t1_interval_coverage"] = False
    if err_m.mean() > err_b.mean() or err_m[tt < 60].mean() > err_b[tt < 60].mean():
        checks["t1_point_vs_baseline"] = False
    t1r["strata"] = {}
    for kind, masks in _strata_t1(e).items():
        t1r["strata"][kind] = {}
        for name, m in masks.items():
            if m.sum() == 0:
                continue
            t1r["strata"][kind][name] = {"n": int(m.sum()), "p50_mae": round(float(err_m[m].mean()), 3), "baseline_mae": round(float(err_b[m].mean()), 3),
                                         "coverage": round(float(((tt[m] >= r["p10"][m]) & (tt[m] <= r["p90"][m])).mean()), 4)}
            if m.sum() >= MIN_STRATUM and err_m[m].mean() > err_b[m].mean():
                checks["t1_no_weak_stratum"] = False
    rep["task1_time_to_start"] = t1r
    t3: dict = {}
    for h in HORIZONS_MIN:
        y, p = (tt <= h).astype(float), r[f"prob_{h}"]
        hard = {k: (v <= h).astype(float) for k, v in base.items()}
        b_base = min(float(((v - y) ** 2).mean()) for v in hard.values())
        brier = float(((p - y) ** 2).mean())
        entry = {"base_rate": round(float(y.mean()), 4), "brier": round(brier, 4), "ece": round(_ece(p, y), 4), "best_baseline_brier": round(b_base, 4),
                 "brier_skill_vs_baseline": round(1 - brier / b_base, 4), "reliability": _reliability(p, y)}
        if direct is not None:
            pd_ = direct[h].predict_proba(t1._frame(e)[T1_FEATURES])[:, 1]
            entry["direct_classifier_brier"], entry["direct_classifier_ece"] = round(float(((pd_ - y) ** 2).mean()), 4), round(_ece(pd_, y), 4)
            if brier > 1.10 * entry["direct_classifier_brier"]:
                checks["t3_derived_vs_direct"] = False
        if entry["ece"] > 0.03:
            checks["t3_calibration"] = False
        if brier >= b_base:
            checks["t3_brier_vs_baseline"] = False
        t3[str(h)] = entry
    rep["task3_watering_need_probability"] = t3

    # ------------------------------------------------------------------ task 2
    m2: dict = {}
    off = df[df.pump_state == 0]
    for h in HORIZONS_MIN:
        col = f"target_moisture_{h}m"
        d = off[off[col].notna()].reset_index(drop=True)
        pred = mm.predict_batch(d, h)
        a, cur = d[col].to_numpy(), d.soil_moisture_pct.to_numpy()
        trend = np.clip(cur + d.moisture_rate_15m_pct_per_min.to_numpy() * h, 0, 100)
        is_no = (d.scenario == "no_irrigation").to_numpy()
        entry: dict = {}
        for label, mask in (("no_irrigation_runs", is_no), ("closed_loop_windows_without_pump_start", ~is_no)):
            sm, sp, st = summary(a[mask], pred[mask]), summary(a[mask], cur[mask]), summary(a[mask], trend[mask])
            imp = cluster_bootstrap_improvement(pred[mask] - a[mask], cur[mask] - a[mask], d.experiment_id.to_numpy()[mask])
            entry[label] = {"model": sm, "persistence": sp, "linear_trend": st, "improvement_vs_persistence": imp}
        no = entry["no_irrigation_runs"]
        if not no["improvement_vs_persistence"]["ci95"][0] > 0.10:
            checks["m_improvement"] = False
        if no["model"]["mae"] > no["linear_trend"]["mae"]:
            checks["m_vs_trend"] = False
        if abs(no["model"]["bias"]) >= 0.5:
            checks["m_bias"] = False
        if not entry["closed_loop_windows_without_pump_start"]["improvement_vs_persistence"]["relative_improvement"] > 0:
            checks["m_closed_loop_windows"] = False
        strata = {"moisture_band": {"<20": cur < 20, "20-50": (cur >= 20) & (cur < 50), "50-80": (cur >= 50) & (cur < 80), ">=80": cur >= 80},
                  "soil_temperature_c": {k: v for k, v in (("<15", d.soil_temperature_c < 15), ("15-25", (d.soil_temperature_c >= 15) & (d.soil_temperature_c < 25)),
                                                          ("25-35", (d.soil_temperature_c >= 25) & (d.soil_temperature_c < 35)), (">=35", d.soil_temperature_c >= 35))},
                  "evaporation_class": {k: d.evaporation_class == k for k in ("slow", "medium", "fast")},
                  "sensor_noise_pct": {str(k): np.isclose(d.noise_pct, k) for k in sorted(d.noise_pct.unique())},
                  "scenario": {k: d.scenario == k for k in sorted(d.scenario.unique())}}
        entry["strata"] = {}
        for kind, masks in strata.items():
            entry["strata"][kind] = {}
            for name, mk in masks.items():
                mk = np.asarray(mk)
                if mk.sum() == 0:
                    continue
                sm, sp = summary(a[mk], pred[mk]), summary(a[mk], cur[mk])
                entry["strata"][kind][name] = {"model": sm, "persistence": sp}
                if mk.sum() >= MIN_STRATUM and (sm["mae"] >= sp["mae"] or abs(sm["bias"]) >= 1.0):
                    checks["m_no_weak_stratum"] = False
        m2[str(h)] = entry
    rep["task2_moisture_no_irrigation"] = m2

    rob = robustness(t1, mm)
    rep["input_robustness"] = rob
    checks["input_robustness"] = not rob["wrongly_accepted"] and rob["not_applicable_cases_ok"]
    rep["acceptance_checks"] = checks
    rep["verdict"] = "ACCEPTED as a simulator-validated prototype" if all(checks.values()) else "NEEDS WORK: " + ", ".join(k for k, v in checks.items() if not v)
    rep["created_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return rep


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--root", default=".")
    p.add_argument("--out", default="reports/stage07b/evaluation_v2.json")
    a = p.parse_args(argv)
    rep = evaluate(Path(a.root).resolve())
    out = Path(a.root) / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, indent=1) + "\n")
    print(rep["verdict"]); print(rep["acceptance_checks"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
