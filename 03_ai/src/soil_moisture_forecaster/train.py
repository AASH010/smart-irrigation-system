"""Train the FINAL artifact from the stage 06 selection and write every document that makes it reproducible.

    python -m soil_moisture_forecaster.train --dataset <prepared dir> --version 1.0.0

Trains on the train split only (validation was used for the selection, test is untouched). Never overwrites a version.
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
import time
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

import joblib

from soil_moisture_forecaster import HORIZONS_MIN, MODEL_NAME
from soil_moisture_forecaster.artifact import ARTIFACT_FILE, CONTRACT_FILE
from soil_moisture_forecaster import compare
from soil_moisture_forecaster.data import load_split, read_manifest, sha256, strided, verify
from soil_moisture_forecaster.features import DEFINITIONS, FEATURE_SETS
from soil_moisture_forecaster.models import TRAIN_STRIDE, make_estimator

MODELS_ROOT = Path(__file__).resolve().parents[2] / "models" / MODEL_NAME
FEATURE_INFO = {  # name -> (unit, where the value comes from)
    "soil_moisture_pct": ("%", "telemetry sensors.soil_moisture_pct (latest reading)"),
    "soil_temperature_c": ("degC", "telemetry sensors.soil_temperature_c (latest reading)"),
    "pump_state": ("0/1", "telemetry actuators.pump_state (latest reading)"),
}


def environment() -> dict:
    libs = ("scikit-learn", "numpy", "pandas", "scipy", "joblib", "threadpoolctl")
    return {"python": platform.python_version(), "platform": platform.platform(),
            "scikit_learn": metadata.version("scikit-learn"), "numpy": metadata.version("numpy"),
            "pandas": metadata.version("pandas"), "joblib": metadata.version("joblib"),
            "requirements_lock": [f"{lib}=={metadata.version(lib)}" for lib in libs]}


def build_contract(version: str, features: list[str], train_df, manifest: dict, model_sha: str, env: dict) -> dict:
    base_defs = {f["name"]: f for f in json.loads((Path(manifest["_dir"]) / "feature_contract.json").read_text())["features"]}
    rows = []
    for name in features:
        if name in DEFINITIONS:
            unit, definition = DEFINITIONS[name]
            source = "derived at inference from the latest moisture reading and the active plant profile thresholds"
        else:
            unit = base_defs[name]["unit"] if name in base_defs else FEATURE_INFO[name][0]
            definition = base_defs[name]["definition"] if name in base_defs else FEATURE_INFO[name][1]
            source = FEATURE_INFO[name][1] if name in FEATURE_INFO else "computed by the backend from the telemetry history, timestamps in seconds"
        rows.append({"name": name, "unit": unit, "definition": definition, "source": source, "null_allowed": False,
                     "training_min": float(train_df[name].min()), "training_max": float(train_df[name].max())})
    return {
        "contract": "aerosoil-model-feature-contract", "contract_version": "1.0",
        "model_name": MODEL_NAME, "model_version": f"{MODEL_NAME}-{version}", "model_file": ARTIFACT_FILE,
        "model_sha256": model_sha, "task": "regression: soil moisture N minutes ahead",
        "horizons_min": list(HORIZONS_MIN), "target": "predicted change in moisture (percentage points); forecast = current + change, clipped to 0-100",
        "features": rows, "feature_order_is_significant": True,
        "plant_profile_inputs": ["moisture_start_pct", "moisture_stop_pct"],
        "missing_value_policy": "no feature may be null, NaN or infinite; the caller must show 'no forecast' instead of guessing",
        "history_rules": "features use readings with timestamp <= now only; lookbacks use the latest reading at or before now - w minutes, "
                         "tolerance 1.5 x the telemetry interval, never interpolated (dataset feature_contract.json time_rules)",
        "not_model_inputs": ["soil_ph", "soil_ec_us_cm", "nitrogen_mg_kg", "phosphorus_mg_kg", "potassium_mg_kg",
                             "descriptive plant profile fields"],
        "dataset_version": manifest["dataset_version"], "training_environment": {k: env[k] for k in ("python", "scikit_learn", "numpy", "pandas", "joblib")},
        "limits": "trained on simulator data only; not evidence of real agronomic efficiency until validated on documented real sensor data",
    }


def train(dataset: Path, version: str, seed: int = 0, models_root: Path | None = None) -> Path:
    manifest = verify(dataset)
    manifest["_dir"] = str(dataset)
    selection = json.loads((compare.REPORT_DIR / "selection.json").read_text())
    if selection["dataset_version"] != manifest["dataset_version"]:
        raise SystemExit("selection.json was made on a different dataset version; rerun the comparison")
    chosen = selection["chosen"]
    features = FEATURE_SETS[chosen["feature_set"]]
    out = (models_root or MODELS_ROOT) / version
    if out.exists():
        raise SystemExit(f"{out} already exists; model versions are never overwritten. Choose a new --version.")
    tmp = out.with_name(f".{version}.tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        full_train = load_split(dataset, "train")
        train_df = strided(full_train, TRAIN_STRIDE[chosen["algorithm"]])
        models, seconds = {}, {}
        for h in HORIZONS_MIN:
            t = time.time()
            est = make_estimator(chosen["algorithm"], chosen["params"], seed)
            est.fit(train_df[features], train_df[f"target_moisture_{h}m"] - train_df["soil_moisture_pct"])
            models[h], seconds[h] = est, round(time.time() - t, 1)
            print(f"trained horizon {h} min in {seconds[h]}s", flush=True)
        joblib.dump({"models": models, "feature_names": features, "horizons": list(HORIZONS_MIN), "delta_target": True},
                    tmp / ARTIFACT_FILE, compress=3)
        env = environment()
        contract = build_contract(version, features, full_train, manifest, sha256(tmp / ARTIFACT_FILE), env)
        (tmp / CONTRACT_FILE).write_text(json.dumps(contract, indent=2) + "\n")
        (tmp / "training_config.json").write_text(json.dumps({
            "model_version": contract["model_version"], "algorithm": chosen["algorithm"], "feature_set": chosen["feature_set"],
            "params": chosen["params"], "seed": seed, "train_row_stride": TRAIN_STRIDE[chosen["algorithm"]],
            "train_rows_used": len(train_df), "train_rows_available": len(full_train), "horizons_min": list(HORIZONS_MIN),
            "target": "moisture(t+h) - moisture(t)", "trained_on": "train split only", "fit_seconds": seconds,
            "selection_rule": selection["rule"], "selection_result": selection["chosen"],
            "created_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "reproduce": f"python -m soil_moisture_forecaster.train --dataset <dataset-{manifest['dataset_version']}> --version {version}"}, indent=2) + "\n")
        (tmp / "dataset_reference.json").write_text(json.dumps({
            "dataset_version": manifest["dataset_version"], "prepared_checksums_sha256": manifest["checksums_sha256"],
            "raw_source": manifest["raw_source"], "counts": manifest["counts"], "split": manifest["split"],
            "split_seed": manifest["split"]["seed"]}, indent=2) + "\n")
        shutil.copy(compare.REPORT_DIR / "selection.json", tmp / "selection.json")
        (tmp / "environment.json").write_text(json.dumps(env, indent=2) + "\n")
        (tmp / "requirements.lock.txt").write_text("\n".join(env["requirements_lock"]) + "\n")
        tmp.rename(out)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="train")
    p.add_argument("--dataset", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--seed", type=int, default=0)
    a = p.parse_args(argv)
    print(f"model written to {train(Path(a.dataset), a.version, a.seed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
