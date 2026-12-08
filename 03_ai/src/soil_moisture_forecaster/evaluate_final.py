"""Stage 06 evaluation report on the TEST split. Runs once per model version (plan rule 8: test never used for selection).

    python -m soil_moisture_forecaster.evaluate_final --dataset <prepared dir> --model-dir models/soil_moisture_forecaster/1.0.0

Acceptance criteria are fixed here, in code, before any test number is seen.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np

from soil_moisture_forecaster import HORIZONS_MIN
from soil_moisture_forecaster.artifact import verify_artifact
from soil_moisture_forecaster.compare import BANDS
from soil_moisture_forecaster.data import load_split, verify
from soil_moisture_forecaster.metrics import cluster_bootstrap_improvement, summary

CRITERIA = {
    "meaningful_improvement": "95 % interval of the relative MAE improvement over persistence is above 10 % at every horizon",
    "no_validation_overfit": "test MAE is within 10 % (relative) of the validation MAE at every horizon",
    "no_weak_segment": "in every scenario, moisture band and pump state with at least 200 test samples the model beats persistence",
    "low_bias": "absolute overall forecast bias is below 0.5 moisture percentage points at every horizon",
}
MIN_SEGMENT = 200


def evaluate(dataset: Path, model_dir: Path) -> dict:
    manifest = verify(dataset)
    contract = verify_artifact(model_dir)
    if contract["dataset_version"] != manifest["dataset_version"]:
        raise SystemExit("the model was trained on a different dataset version")
    out_path = model_dir / "evaluation_report.json"
    if out_path.exists():
        raise SystemExit(f"{out_path} exists: the test split was already used for this model version. Train a new version.")
    bundle = joblib.load(model_dir / contract["model_file"])
    feats = bundle["feature_names"]
    test = load_split(dataset, "test")
    groups = test["experiment_id"].to_numpy()
    current = test["soil_moisture_pct"].to_numpy()
    selection = json.loads((model_dir / "selection.json").read_text())
    val_mae = selection["candidates"][0]  # best candidate row is the chosen one (checked below)
    chosen = next(c for c in selection["candidates"] if c["algorithm"] == selection["chosen"]["algorithm"]
                  and c["feature_set"] == selection["chosen"]["feature_set"])
    report = {"model_version": contract["model_version"], "dataset_version": manifest["dataset_version"],
              "test_samples": len(test), "test_experiments": int(test["experiment_id"].nunique()),
              "criteria": CRITERIA, "horizons": {}}
    checks = {k: True for k in CRITERIA}
    for h in HORIZONS_MIN:
        actual = test[f"target_moisture_{h}m"].to_numpy()
        pred = np.clip(current + bundle["models"][h].predict(test[feats]), 0, 100)
        persistence = current
        s_model, s_pers = summary(actual, pred), summary(actual, persistence)
        imp = cluster_bootstrap_improvement(pred - actual, persistence - actual, groups)
        entry = {"model": s_model, "persistence": s_pers, "improvement_vs_persistence": imp,
                 "validation_mae": chosen["mae_by_horizon"][str(h)],
                 "test_vs_validation_mae": round(s_model["mae"] / chosen["mae_by_horizon"][str(h)] - 1, 4), "segments": {}}
        segments = {"scenario": {sc: (test["scenario"] == sc).to_numpy() for sc in sorted(test["scenario"].unique())},
                    "moisture_band": {n: f(current) for n, f in BANDS},
                    "pump_state": {str(p): (test["pump_state"] == p).to_numpy() for p in (0, 1)}}
        for kind, masks in segments.items():
            entry["segments"][kind] = {}
            for name, m in masks.items():
                if m.sum() == 0:
                    continue
                sm, sp = summary(actual[m], pred[m]), summary(actual[m], persistence[m])
                entry["segments"][kind][name] = {"model": sm, "persistence": sp}
                if m.sum() >= MIN_SEGMENT and sm["mae"] >= sp["mae"]:
                    checks["no_weak_segment"] = False
        if not imp["ci95"][0] > 0.10:
            checks["meaningful_improvement"] = False
        if abs(entry["test_vs_validation_mae"]) > 0.10:
            checks["no_validation_overfit"] = False
        if abs(s_model["bias"]) >= 0.5:
            checks["low_bias"] = False
        report["horizons"][str(h)] = entry
        print(f"h={h}: test MAE {s_model['mae']} (validation {entry['validation_mae']}), persistence {s_pers['mae']}, "
              f"improvement {imp['relative_improvement']:.1%} {imp['ci95']}, bias {s_model['bias']}", flush=True)
    report["acceptance_checks"] = checks
    report["verdict"] = ("ACCEPTED for integration as a simulator-validated forecaster; real-sensor validation is still required"
                         if all(checks.values()) else "NEEDS IMPROVEMENT: " + ", ".join(k for k, v in checks.items() if not v))
    report["created_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    report["not_covered_yet"] = ["Threshold Timing Error (needs the forecast path from stage 08)", "invalid/missing input handling tests (stage 07)",
                                 "real sensor data"]
    out_path.write_text(json.dumps(report, indent=1) + "\n")
    return report


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="evaluate_final")
    p.add_argument("--dataset", required=True)
    p.add_argument("--model-dir", required=True)
    a = p.parse_args(argv)
    r = evaluate(Path(a.dataset), Path(a.model_dir))
    print(r["verdict"])
    print({k: v for k, v in r["acceptance_checks"].items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
