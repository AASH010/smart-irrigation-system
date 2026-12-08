"""Stage 07: deeper evaluation of the FROZEN model on an independent holdout (no tuning, no retraining).

    python -m soil_moisture_forecaster.stage07 --holdout data/datasets/dataset-stage07-holdout \
        --raw-holdout data/datasets/raw-stage07-holdout-500exp-seed77070 --model-dir models/soil_moisture_forecaster/1.0.0

Why a new holdout: the stage 05 test split was used once, in stage 06 (plan rule 8). Stage 07 therefore evaluates on experiments
generated from a different master seed (77070); no experiment seed overlaps the training data (checked here). All three splits of the
holdout dataset are pooled because none of them was ever seen by the model.

The acceptance criteria below are fixed in code before any holdout number is looked at.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from soil_moisture_forecaster import HORIZONS_MIN, robustness
from soil_moisture_forecaster.artifact import Forecaster, verify_artifact
from soil_moisture_forecaster.compare import BANDS
from soil_moisture_forecaster.data import load_split, verify
from soil_moisture_forecaster.metrics import cluster_bootstrap_improvement, summary
from soil_moisture_forecaster.timing import evaluate_timing

CRITERIA = {
    "meaningful_improvement": "95 % interval of the relative MAE improvement over persistence is above 10 % at every horizon (holdout)",
    "matches_stage06_test": "holdout MAE is within 15 % (relative) of the stage 06 test MAE at every horizon",
    "no_weak_stratum": "in every stratum with at least 200 samples the model beats persistence at every horizon",
    "no_large_stratum_bias": "absolute bias is below 2.0 moisture points in every stratum with at least 200 samples, at every horizon",
    "input_robustness": "every invalid input is refused with InputError and every valid boundary input returns a forecast in 0-100",
    "batch_matches_loader": "the batch predictions used here equal Forecaster.predict on 300 random rows (same numbers as production inference)",
    "timing_beats_trend": "for the start and the stop threshold: crossing-detection F1 is not below the linear-trend baseline and the median absolute timing error is at most 10 minutes",
}
MIN_STRATUM = 200


def load_holdout(holdout: Path, raw: Path) -> pd.DataFrame:
    verify(holdout)
    df = pd.concat([load_split(holdout, s) for s in ("train", "validation", "test")], ignore_index=True)
    exp = pd.read_csv(raw / "experiments.csv", usecols=["experiment_id", "evaporation_class", "gain_class", "noise_pct", "temperature_c"])
    return df.merge(exp.rename(columns={"temperature_c": "experiment_base_temperature_c"}), on="experiment_id", how="left", validate="m:1")


def strata(df: pd.DataFrame) -> dict[str, dict[str, np.ndarray]]:
    cur = df["soil_moisture_pct"].to_numpy()
    temp = df["soil_temperature_c"].to_numpy()
    start, gap = df["moisture_start_pct"].to_numpy(), (df["moisture_stop_pct"] - df["moisture_start_pct"]).to_numpy()
    recent = ((df["pump_state_duration_min"] <= 5) & (df["pump_state_duration_censored"] == 0)).to_numpy()
    return {
        "scenario": {s: (df["scenario"] == s).to_numpy() for s in sorted(df["scenario"].unique())},
        "moisture_band": {n: f(cur) for n, f in BANDS},
        "pump_state": {"off": (df["pump_state"] == 0).to_numpy(), "on": (df["pump_state"] == 1).to_numpy()},
        "pump_just_switched_(<=5min)": {"yes": recent, "no": ~recent},
        "soil_temperature_c": {"<15": temp < 15, "15-25": (temp >= 15) & (temp < 25), "25-35": (temp >= 25) & (temp < 35), ">=35": temp >= 35},
        "evaporation_class": {c: (df["evaporation_class"] == c).to_numpy() for c in ("slow", "medium", "fast")},
        "watering_gain_class": {c: (df["gain_class"] == c).to_numpy() for c in ("low", "medium", "high")},
        "sensor_noise_pct": {str(n): np.isclose(df["noise_pct"].to_numpy(), n) for n in sorted(df["noise_pct"].unique())},
        "profile_start_threshold": {"<25": start < 25, "25-40": (start >= 25) & (start < 40), ">=40": start >= 40},
        "profile_hysteresis_gap": {"<25": gap < 25, "25-35": (gap >= 25) & (gap < 35), ">=35": gap >= 35},
    }


def temperature_sensitivity(models: dict, feats: list[str], df: pd.DataFrame, stride: int = 20) -> dict:
    """Informational counterfactual: the same rows with the soil temperature shifted. Not a pass/fail criterion."""
    sub = df.iloc[::stride]
    out = {}
    for h in HORIZONS_MIN:
        base = models[h].predict(sub[feats])
        entry = {}
        for shift in (-10.0, -5.0, 5.0, 10.0):
            x = sub[feats].copy()
            x["soil_temperature_c"] = np.clip(x["soil_temperature_c"] + shift, -40, 80)
            entry[f"{shift:+.0f}C"] = round(float((models[h].predict(x) - base).mean()), 4)
        out[str(h)] = {"mean_forecast_change_points": entry, "rows": int(len(sub))}
    return out


def evaluate(holdout: Path, raw: Path, model_dir: Path) -> dict:
    contract = verify_artifact(model_dir)
    stage06 = json.loads((model_dir / "evaluation_report.json").read_text())
    df = load_holdout(holdout, raw)
    bundle = joblib.load(model_dir / contract["model_file"])
    feats, models = bundle["feature_names"], {int(h): m for h, m in bundle["models"].items()}
    groups, cur = df["experiment_id"].to_numpy(), df["soil_moisture_pct"].to_numpy()
    preds = {h: np.clip(cur + models[h].predict(df[feats]), 0, 100) for h in HORIZONS_MIN}
    checks = {k: True for k in CRITERIA}
    report: dict = {"model_version": contract["model_version"], "holdout": holdout.name, "samples": int(len(df)),
                    "experiments": int(df["experiment_id"].nunique()), "criteria": CRITERIA, "horizons": {}}

    for h in HORIZONS_MIN:
        actual, pred = df[f"target_moisture_{h}m"].to_numpy(), preds[h]
        sm, sp = summary(actual, pred), summary(actual, cur)
        imp = cluster_bootstrap_improvement(pred - actual, cur - actual, groups)
        ref = stage06["horizons"][str(h)]["model"]["mae"]
        rel = round(sm["mae"] / ref - 1, 4)
        entry = {"model": sm, "persistence": sp, "improvement_vs_persistence": imp, "stage06_test_mae": ref, "holdout_vs_stage06_test": rel, "strata": {}}
        if not imp["ci95"][0] > 0.10:
            checks["meaningful_improvement"] = False
        if abs(rel) > 0.15:
            checks["matches_stage06_test"] = False
        for kind, masks in strata(df).items():
            entry["strata"][kind] = {}
            for name, m in masks.items():
                if m.sum() == 0:
                    continue
                a, b = summary(actual[m], pred[m]), summary(actual[m], cur[m])
                entry["strata"][kind][name] = {"model": a, "persistence": b,
                                               "relative_improvement": round(1 - a["mae"] / b["mae"], 4) if b["mae"] else None}
                if m.sum() >= MIN_STRATUM:
                    if a["mae"] >= b["mae"]:
                        checks["no_weak_stratum"] = False
                    if abs(a["bias"]) >= 2.0:
                        checks["no_large_stratum_bias"] = False
        report["horizons"][str(h)] = entry
        print(f"h={h}: holdout MAE {sm['mae']} (stage06 test {ref}), persistence {sp['mae']}, improvement {imp['relative_improvement']:.1%} {imp['ci95']}", flush=True)

    fc = Forecaster.load(model_dir)
    rng = np.random.default_rng(7)
    pick = rng.choice(len(df), 300, replace=False)
    base_cols = [f for f in feats if not f.startswith("moisture_margin")]
    worst = 0.0
    for i in pick:
        row = {c: float(df.iloc[i][c]) for c in base_cols + ["moisture_start_pct", "moisture_stop_pct"]}
        for h in HORIZONS_MIN:
            worst = max(worst, abs(fc.predict(row, h).moisture_pct - float(preds[h][i])))
    report["batch_vs_loader_max_abs_difference"] = round(worst, 4)
    checks["batch_matches_loader"] = worst < 0.01

    rob = robustness.run(fc)
    report["input_robustness"] = rob
    checks["input_robustness"] = not rob["accepted_wrongly"] and not rob["valid_edge_failed"]

    paths = np.column_stack([cur, preds[15], preds[30], preds[60]])
    timing = evaluate_timing(df, paths)
    report["threshold_timing"] = timing
    for kind, t in timing.items():
        m, b = t["model"], t["linear_trend_baseline"]
        if (m["f1"] or 0) < (b["f1"] or 0) or m.get("timing_median_abs_min", 99) > 10:
            checks["timing_beats_trend"] = False
    report["temperature_sensitivity"] = temperature_sensitivity(models, feats, df)
    report["acceptance_checks"] = checks
    report["verdict"] = ("ACCEPTED for stage 08 (recommendation layer) as a simulator-validated forecaster" if all(checks.values())
                         else "NEEDS WORK: " + ", ".join(k for k, v in checks.items() if not v))
    report["created_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return report


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="stage07")
    p.add_argument("--holdout", required=True)
    p.add_argument("--raw-holdout", required=True)
    p.add_argument("--model-dir", required=True)
    p.add_argument("--train-dataset", default=None, help="optional: prepared training dataset, used to prove no experiment seed overlaps")
    p.add_argument("--out", default="reports/stage07/evaluation_stage07.json")
    a = p.parse_args(argv)
    if a.train_dataset:
        tr = set(pd.read_csv(Path(a.train_dataset) / "train.csv", usecols=["seed"])["seed"])
        ho = set(pd.read_csv(Path(a.raw_holdout) / "experiments.csv", usecols=["seed"])["seed"])
        if tr & ho:
            raise SystemExit(f"holdout shares {len(tr & ho)} experiment seeds with the training data")
    r = evaluate(Path(a.holdout), Path(a.raw_holdout), Path(a.model_dir))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(r, indent=1) + "\n")
    print(r["verdict"])
    print(r["acceptance_checks"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
