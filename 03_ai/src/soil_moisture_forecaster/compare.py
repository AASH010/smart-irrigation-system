"""Stage 06 model comparison. Uses ONLY the train and validation splits; the test split is never loaded here (plan rule 8).

    python -m soil_moisture_forecaster.compare tune     --dataset <prepared dir> --algo gradient_boosting --fset B_threshold_margins
    python -m soil_moisture_forecaster.compare evaluate --dataset <prepared dir> --algo gradient_boosting --fset B_threshold_margins
    python -m soil_moisture_forecaster.compare select   --dataset <prepared dir>

Selection rule, fixed BEFORE the runs (see ``SELECTION_RULE``): the model must reliably beat persistence at every
horizon; among the candidates whose mean validation MAE is within 1 % of the best, the SIMPLEST one wins.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

from soil_moisture_forecaster import HORIZONS_MIN
from soil_moisture_forecaster.data import load_split, strided, verify
from soil_moisture_forecaster.features import FEATURE_SETS
from soil_moisture_forecaster.metrics import cluster_bootstrap_improvement, summary
from soil_moisture_forecaster.models import GRIDS, TRAIN_STRIDE, make_estimator

REPORT_DIR = Path(__file__).resolve().parents[2] / "reports" / "stage06"
ALGO_RANK = {"ridge": 0, "gradient_boosting": 1, "gradient_boosting_classic": 1, "random_forest": 2}
FSET_RANK = {"A_base": 0, "B_threshold_margins": 1}
SELECTION_RULE = {
    "metric": "mean validation MAE over the horizons 15, 30 and 60 minutes (mean over seeds)",
    "must_beat_persistence": "the 95 % cluster-bootstrap interval of the relative MAE improvement must be above 0 at every horizon",
    "equivalence_margin": 0.01,
    "tie_break": "among candidates within 1 % (relative) of the best MAE choose the simplest: "
                 "feature set A before B, then ridge < gradient boosting < random forest",
    "test_split": "not used for any selection step",
}
BANDS = (("<20", lambda m: m < 20), ("20-70", lambda m: (m >= 20) & (m < 70)),
         ("70-85", lambda m: (m >= 70) & (m < 85)), (">=85", lambda m: m >= 85))


def _tag(algo: str, fset: str) -> str:
    return f"{algo}__{fset}"


def _fit_predict(algo, params, feats, train, valid, horizon, seed):
    est = make_estimator(algo, params, seed)
    est.fit(train[feats], train[f"target_moisture_{horizon}m"] - train["soil_moisture_pct"])
    return valid["soil_moisture_pct"].to_numpy() + est.predict(valid[feats])


def tune(dataset: Path, algo: str, fset: str, horizon: int = 30) -> dict:
    verify(dataset)
    feats = FEATURE_SETS[fset]
    train = strided(load_split(dataset, "train"), TRAIN_STRIDE[algo])
    valid = load_split(dataset, "validation")
    rows = []
    for params in GRIDS[algo]:
        t = time.time()
        pred = _fit_predict(algo, params, feats, train, valid, horizon, seed=0)
        s = summary(valid[f"target_moisture_{horizon}m"].to_numpy(), pred)
        rows.append({"params": params, "validation_mae": s["mae"], "fit_seconds": round(time.time() - t, 1)})
        print(f"  {algo} {fset} {params} -> MAE {s['mae']} ({rows[-1]['fit_seconds']}s)", flush=True)
    best = min(rows, key=lambda r: r["validation_mae"])
    result = {"algorithm": algo, "feature_set": fset, "tuned_at_horizon_min": horizon, "train_rows": len(train),
              "grid": rows, "best_params": best["params"]}
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / f"tuning_{_tag(algo, fset)}.json").write_text(json.dumps(result, indent=1))
    return result


def evaluate(dataset: Path, algo: str, fset: str, seeds: tuple[int, ...]) -> dict:
    verify(dataset)
    tuning = json.loads((REPORT_DIR / f"tuning_{_tag(algo, fset)}.json").read_text())
    params = tuning["best_params"]
    feats = FEATURE_SETS[fset]
    train = strided(load_split(dataset, "train"), TRAIN_STRIDE[algo])
    valid = load_split(dataset, "validation")
    groups = valid["experiment_id"].to_numpy()
    out = {"algorithm": algo, "feature_set": fset, "params": params, "seeds": list(seeds), "train_rows": len(train), "horizons": {}}
    for h in HORIZONS_MIN:
        actual = valid[f"target_moisture_{h}m"].to_numpy()
        per_seed = []
        for seed in seeds:
            t = time.time()
            pred = _fit_predict(algo, params, feats, train, valid, h, seed)
            per_seed.append((summary(actual, pred), pred, round(time.time() - t, 1)))
        maes = [s["mae"] for s, _, _ in per_seed]
        pred = per_seed[0][1]
        persistence_err = valid["soil_moisture_pct"].to_numpy() - actual
        err = pred - actual
        entry = {
            "mae_mean": round(float(np.mean(maes)), 4), "mae_std_over_seeds": round(float(np.std(maes)), 4),
            "seed0": per_seed[0][0], "fit_seconds": per_seed[0][2],
            "vs_persistence": cluster_bootstrap_improvement(err, persistence_err, groups),
            "by_scenario": {sc: summary(actual[m], pred[m]) for sc in sorted(valid["scenario"].unique())
                            for m in [(valid["scenario"] == sc).to_numpy()]},
            "by_moisture_band": {name: summary(actual[m], pred[m]) for name, f in BANDS
                                 for m in [f(valid["soil_moisture_pct"].to_numpy())] if m.sum()},
            "by_pump_state": {str(p): summary(actual[m], pred[m]) for p in (0, 1)
                              for m in [(valid["pump_state"] == p).to_numpy()]},
        }
        out["horizons"][str(h)] = entry
        print(f"  {algo} {fset} h={h}: MAE {entry['mae_mean']} +-{entry['mae_std_over_seeds']}  "
              f"improvement vs persistence {entry['vs_persistence']['relative_improvement']:.1%} {entry['vs_persistence']['ci95']}", flush=True)
    (REPORT_DIR / f"evaluation_{_tag(algo, fset)}.json").write_text(json.dumps(out, indent=1))
    return out


def persistence_report(dataset: Path) -> dict:
    valid = load_split(dataset, "validation")
    out = {"horizons": {str(h): summary(valid[f"target_moisture_{h}m"].to_numpy(), valid["soil_moisture_pct"].to_numpy())
                        for h in HORIZONS_MIN}}
    out["mae_mean"] = round(float(np.mean([v["mae"] for v in out["horizons"].values()])), 4)
    return out


def select(dataset: Path) -> dict:
    manifest = verify(dataset)
    persistence = persistence_report(dataset)
    rows = []
    for path in sorted(REPORT_DIR.glob("evaluation_*.json")):
        ev = json.loads(path.read_text())
        mean_mae = float(np.mean([ev["horizons"][str(h)]["mae_mean"] for h in HORIZONS_MIN]))
        beats = all(ev["horizons"][str(h)]["vs_persistence"]["ci95"][0] > 0 for h in HORIZONS_MIN)
        rows.append({"algorithm": ev["algorithm"], "feature_set": ev["feature_set"], "mean_validation_mae": round(mean_mae, 4),
                     "beats_persistence_at_every_horizon": beats, "params": ev["params"],
                     "mae_by_horizon": {h: ev["horizons"][h]["mae_mean"] for h in ev["horizons"]},
                     "improvement_vs_persistence": {h: ev["horizons"][h]["vs_persistence"]["relative_improvement"] for h in ev["horizons"]},
                     "seed_std": {h: ev["horizons"][h]["mae_std_over_seeds"] for h in ev["horizons"]},
                     "complexity": [FSET_RANK[ev["feature_set"]], ALGO_RANK[ev["algorithm"]]]})
    eligible = [r for r in rows if r["beats_persistence_at_every_horizon"]]
    if not eligible:
        raise SystemExit("no candidate reliably beats persistence; do not adopt a model")
    best = min(eligible, key=lambda r: r["mean_validation_mae"])
    margin = SELECTION_RULE["equivalence_margin"]
    equivalent = [r for r in eligible if r["mean_validation_mae"] <= best["mean_validation_mae"] * (1 + margin)]
    chosen = min(equivalent, key=lambda r: (sum(r["complexity"]), r["mean_validation_mae"]))
    result = {"dataset_version": manifest["dataset_version"], "rule": SELECTION_RULE, "persistence_validation": persistence,
              "candidates": sorted(rows, key=lambda r: r["mean_validation_mae"]),
              "best_by_mae": best["algorithm"] + " / " + best["feature_set"],
              "equivalent_within_margin": [f"{r['algorithm']} / {r['feature_set']}" for r in equivalent],
              "chosen": {"algorithm": chosen["algorithm"], "feature_set": chosen["feature_set"], "params": chosen["params"],
                         "mean_validation_mae": chosen["mean_validation_mae"]}}
    (REPORT_DIR / "selection.json").write_text(json.dumps(result, indent=1))
    return result


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="compare")
    p.add_argument("command", choices=("tune", "evaluate", "select"))
    p.add_argument("--dataset", required=True)
    p.add_argument("--algo", choices=sorted(GRIDS))
    p.add_argument("--fset", choices=sorted(FEATURE_SETS))
    p.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    a = p.parse_args(argv)
    ds = Path(a.dataset)
    if a.command == "tune":
        tune(ds, a.algo, a.fset)
    elif a.command == "evaluate":
        evaluate(ds, a.algo, a.fset, tuple(a.seeds))
    else:
        print(json.dumps(select(ds)["chosen"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
