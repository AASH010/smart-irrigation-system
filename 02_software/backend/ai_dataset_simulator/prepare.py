"""Stage 05: turn a RAW run into the final, documented train / validation / test dataset.

    python -m ai_dataset_simulator.prepare --raw-run ./out/raw-run --out ./out --name prepared-run

Input : a raw run written by ``python -m ai_dataset_simulator --raw-only`` (its checksums are verified first).
Output: ``<out>/<name>/`` with train.csv, validation.csv, test.csv, feature_contract.json, splits.json,
        preparation_report.json, prepared_manifest.json and DATASET_CARD.md. Never overwrites; raw files are untouched.

Rules (master plan 7.5): no invalid/stale/duplicate readings, no invented readings across gaps, whole experiments
are split between train / validation / test, the test split exists only for the final evaluation (stage 07), and
every step and setting is recorded so the dataset can be rebuilt.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import random
import shutil
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ai_dataset_simulator import GENERATOR_VERSION
from ai_dataset_simulator.diagnostics import balance_warnings, coverage_flags, split_summary
from ai_dataset_simulator.samples import (
    META_COLUMNS, PrepareConfig, PrepareConfigError, build_samples, clean_readings, feature_columns, target_columns,
)
from ai_dataset_simulator.writer import _sha256, _write_csv

PREPARED_SCHEMA_VERSION = "1.0"
FEATURE_CONTRACT_VERSION = "1.0"
RAW_FILES = ("raw_telemetry.csv", "experiments.csv", "profiles.json")
SPLITS = ("train", "validation", "test")
OUTPUT_FILES = ("train.csv", "validation.csv", "test.csv", "feature_contract.json", "splits.json",
                "preparation_report.json", "DATASET_CARD.md")


class PrepareError(RuntimeError):
    pass


# --------------------------------------------------------------------------- reading the raw layer
def _f(text: str) -> float | None:
    return None if text == "" else float(text)


def _b(text: str) -> bool | None:
    return None if text == "" else text.strip().lower() == "true"


def read_raw_run(raw_dir: Path) -> dict[str, Any]:
    manifest_path = raw_dir / "dataset_manifest.json"
    if not manifest_path.is_file():
        raise PrepareError(f"{raw_dir} is not a raw run (dataset_manifest.json missing)")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name in RAW_FILES:
        expected = manifest.get("checksums_sha256", {}).get(name)
        if expected is None or not (raw_dir / name).is_file() or _sha256(raw_dir / name) != expected:
            raise PrepareError(f"raw file {name} is missing or does not match the manifest checksum; refusing to prepare")
    if not all(manifest.get("integrity_checks", {}).values()):
        raise PrepareError("the raw run's own integrity checks did not all pass")

    experiments: dict[str, dict[str, Any]] = {}
    with (raw_dir / "experiments.csv").open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            experiments[r["experiment_id"]] = {
                **r, "seed": int(r["seed"]), "profile_version": int(r["profile_version"]),
                "moisture_start_pct": float(r["moisture_start_pct"]), "moisture_stop_pct": float(r["moisture_stop_pct"]),
                "telemetry_interval_s": int(r["telemetry_interval_s"]), "noise_pct": float(r["noise_pct"]),
                "temperature_c": float(r["temperature_c"]), "evaporation_pct_per_min": float(r["evaporation_pct_per_min"]),
                "watering_gain_pct_per_min": float(r["watering_gain_pct_per_min"]),
                "initial_moisture_pct": float(r["initial_moisture_pct"]),
                "pump_transitions": int(r["pump_transitions"]), "has_drying_phase": r["has_drying_phase"] == "true",
                "has_watering_phase": r["has_watering_phase"] == "true",
            }
    profiles = {p["experiment_id"]: p for p in json.loads((raw_dir / "profiles.json").read_text())["profiles"]}
    for exp_id, e in experiments.items():
        p = profiles.get(exp_id)
        if p is None or p["moisture_start_pct"] != e["moisture_start_pct"] or p["moisture_stop_pct"] != e["moisture_stop_pct"] \
                or p["version"] != e["profile_version"]:
            raise PrepareError(f"experiment {exp_id}: profiles.json does not match experiments.csv")

    readings: dict[str, list[dict[str, Any]]] = defaultdict(list)
    sensor_cols = ("soil_moisture_pct", "soil_temperature_c", "soil_ec_us_cm", "soil_ph",
                   "nitrogen_mg_kg", "phosphorus_mg_kg", "potassium_mg_kg")
    with (raw_dir / "raw_telemetry.csv").open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["experiment_id"] not in experiments:
                raise PrepareError(f"raw row of unknown experiment {r['experiment_id']}")
            readings[r["experiment_id"]].append({
                "seq": int(r["seq"]), "device_id": r["device_id"], "timestamp": int(r["timestamp"]),
                **{c: _f(r[c]) for c in sensor_cols}, "pump_state": _b(r["pump_state"]), "valid": _b(r["valid"]),
            })
    return {"manifest": manifest, "experiments": experiments, "readings": readings}


# --------------------------------------------------------------------------- splitting
BALANCE_COVARIATES = ("moisture_start_pct", "moisture_stop_pct", "temperature_c", "evaporation_pct_per_min",
                      "watering_gain_pct_per_min", "noise_pct", "initial_moisture_pct")


def _assign_once(by_scenario: dict[str, list[dict]], cfg: PrepareConfig, seed: int, candidate: int) -> dict[str, str]:
    assignment: dict[str, str] = {}
    for scenario, items in sorted(by_scenario.items()):
        for b in range(0, len(items), cfg.split_block_size):
            ids = [e["experiment_id"] for e in items[b:b + cfg.split_block_size]]
            random.Random(f"{seed}:{candidate}:{scenario}:{b // cfg.split_block_size}:split").shuffle(ids)
            n_test, n_val = round(len(ids) * cfg.test_fraction), round(len(ids) * cfg.val_fraction)
            for i, exp_id in enumerate(ids):
                assignment[exp_id] = "test" if i < n_test else "validation" if i < n_test + n_val else "train"
    return assignment


def imbalance_score(assignment: dict[str, str], experiments: dict[str, dict[str, Any]]) -> float:
    """Sum over validation/test and over the experiment covariates of |standardized mean difference| vs train."""
    from ai_dataset_simulator.diagnostics import _smd
    total = 0.0
    for other in ("validation", "test"):
        for col in BALANCE_COVARIATES:
            a = [e[col] for i, e in experiments.items() if assignment[i] == "train"]
            b = [e[col] for i, e in experiments.items() if assignment[i] == other]
            total += _smd(a, b) or 0.0
    return round(total, 4)


def assign_splits(experiments: dict[str, dict[str, Any]], cfg: PrepareConfig, seed: int) -> tuple[dict[str, str], dict[str, Any]]:
    """Whole experiments -> train / validation / test, stratified by scenario and balanced on experiment covariates.

    Inside each scenario experiments are sorted by (evaporation class, gain class, noise, start threshold) and cut into
    blocks; each block is split in the wanted proportions. Among ``cfg.split_candidates`` seeded candidate assignments
    the one whose splits look most alike (experiment covariates only; never labels or any model score) is kept, so
    nothing depends on a lucky draw. Returns the assignment and a small record of how it was chosen.
    """
    by_scenario: dict[str, list[dict]] = defaultdict(list)
    for e in experiments.values():
        by_scenario[e["scenario"]].append(e)
    for items in by_scenario.values():
        items.sort(key=lambda e: (e["evaporation_class"], e["gain_class"], e["noise_pct"], e["moisture_start_pct"], e["experiment_id"]))
    best, best_score, first_score, best_k = None, float("inf"), None, 0
    for k in range(cfg.split_candidates):
        cand = _assign_once(by_scenario, cfg, seed, k)
        score = imbalance_score(cand, experiments)
        first_score = score if first_score is None else first_score
        if score < best_score:
            best, best_score, best_k = cand, score, k
    for scenario, items in sorted(by_scenario.items()):
        for split in SPLITS:
            if not any(best[e["experiment_id"]] == split for e in items):
                raise PrepareError(f"scenario {scenario!r} has {len(items)} experiments: too few to put at least "
                                   f"one in every split. Run more experiments per scenario.")
    return best, {"candidates_tried": cfg.split_candidates, "chosen_candidate": best_k,
                  "imbalance_score_chosen": best_score, "imbalance_score_first_candidate": first_score,
                  "balanced_on": list(BALANCE_COVARIATES)}


# --------------------------------------------------------------------------- documents
def feature_contract(cfg: PrepareConfig, dataset_version: str) -> dict[str, Any]:
    defs = {
        "soil_moisture_pct": ("%", "latest soil moisture reading at time t"),
        "soil_temperature_c": ("degC", "latest soil temperature reading at time t"),
        "pump_state": ("0/1", "pump state reported in the reading at time t"),
        "minutes_since_last_watering": ("min", "minutes since pump_state was last observed ON (0 while ON); "
                                               "if never ON since the first reading: minutes since the first reading (censored)"),
        "no_watering_in_history": ("0/1", "1 when minutes_since_last_watering is censored"),
        "pump_state_duration_min": ("min", "minutes since pump_state last changed (or since the first reading)"),
        "pump_state_duration_censored": ("0/1", "1 when the pump state has not changed since the first reading"),
    }
    for w in cfg.lookbacks_min:
        defs[f"moisture_change_{w}m"] = ("%-points", f"moisture(t) - moisture of the latest reading at or before t-{w} min")
        defs[f"moisture_rate_{w}m_pct_per_min"] = ("%-points/min", f"that change divided by the real elapsed minutes between the two timestamps")
    feats = [{"name": c, "unit": defs[c][0], "definition": defs[c][1], "uses_future_data": False, "null_allowed": False}
             for c in feature_columns(cfg)]
    targets = [{"name": f"target_moisture_{p}m", "unit": "%", "definition": f"moisture of the first reading at or after t+{p} min"}
               for p in cfg.path_points_min]
    targets += [
        {"name": "minutes_to_start_threshold", "unit": "min", "definition": f"minutes until the first reading with moisture <= moisture_start_pct within the next {cfg.window_min} min (0 if already at or below); EMPTY when not reached (censored)"},
        {"name": "start_threshold_crossed", "unit": "0/1", "definition": "1 when the start threshold is reached within the observation window; 0 = censored"},
        {"name": "minutes_to_stop_threshold", "unit": "min", "definition": "same for moisture >= moisture_stop_pct; EMPTY when not reached"},
        {"name": "stop_threshold_crossed", "unit": "0/1", "definition": "1 when the stop threshold is reached within the observation window"},
    ]
    targets += [{"name": f"label_watering_need_{h}m", "unit": "0/1",
                 "definition": f"1 if any observed reading in [t, t+{h} min] has moisture <= moisture_start_pct. A purely temporal "
                               f"definition of the observed path; it does not imitate pump decisions"} for h in cfg.ai_horizons_min]
    return {
        "contract": "aerosoil-feature-contract", "contract_version": FEATURE_CONTRACT_VERSION, "dataset_version": dataset_version,
        "features": feats, "targets": targets,
        "metadata_columns": list(META_COLUMNS), "group_column": "experiment_id",
        "excluded_from_model_inputs": {
            "soil_ph, soil_ec_us_cm, nitrogen_mg_kg, phosphorus_mg_kg, potassium_mg_kg": "kept in the raw layer only until experiments show they help (plan 2.3)",
            "moisture_start_pct, moisture_stop_pct": "decision-layer inputs and threshold-target definition, not model inputs (plan 7.3); "
                                                     "a model may use them only after a test shows a predictive reason",
            "plant_type, growth_stage, soil_type, growing_context": "descriptive metadata only in the first release",
        },
        "time_rules": {
            "features_use": "readings with timestamp <= t only",
            "targets_use": "readings after t only",
            "tolerance": f"{cfg.tolerance_factor} x the experiment's telemetry interval around the wanted instant; nothing is interpolated",
            "gaps": "a sample exists only if every lookback and every path point has a reading within tolerance",
            "ai_forecast_horizon_minutes_options": list(cfg.ai_horizons_min),
            "observation_window_min": cfg.window_min,
        },
    }


def dataset_card(manifest: dict[str, Any]) -> str:
    c, q, s = manifest["counts"], manifest["quality_policy_applied"], manifest["split"]
    lines = [
        f"# Dataset card: {manifest['dataset_version']}", "",
        "Simulator-generated data for training a soil-moisture forecasting model. It does not prove real agronomic "
        "efficiency; validate on documented real sensor data before any real-world claim.", "",
        "## Origin",
        f"- Raw run: `{manifest['raw_source']['dataset_version']}` (matrix fingerprint `{manifest['raw_source']['matrix_checksum'][:16]}...`).",
        f"- Generator {GENERATOR_VERSION}; prepared with schema {PREPARED_SCHEMA_VERSION}; feature contract {FEATURE_CONTRACT_VERSION}.",
        f"- Created {manifest['created_at_utc']}.", "",
        "## Size",
        f"- Experiments: {c['experiments']} (train {s['experiment_counts']['train']}, validation {s['experiment_counts']['validation']}, test {s['experiment_counts']['test']}).",
        f"- Raw readings: {c['raw_readings']}; used after quality policy: {c['clean_readings']}.",
        f"- Samples: train {c['train_samples']}, validation {c['validation_samples']}, test {c['test_samples']}.", "",
        "## Quality policy",
        *[f"- {k}: dropped {v}" for k, v in sorted(q["dropped_readings"].items())],
        *[f"- skipped samples, {k}: {v}" for k, v in sorted(q["skipped_samples"].items())],
        "- Gaps are never filled; a sample needs every lookback and every future path point within tolerance.", "",
        "## Split",
        f"- {s['method']}",
        "- Whole experiments never cross splits. The test split must not be used to choose or tune a model (stage 07 only).", "",
        "## Warnings", *([f"- {w}" for w in manifest["warnings"]] or ["- none"]), "",
        "## Files",
        *[f"- `{n}`" for n in (*OUTPUT_FILES[:-1], "prepared_manifest.json", "DATASET_CARD.md")],
    ]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- the pipeline
def prepare_dataset(raw_dir: Path | str, out_base: Path | str, name: str, cfg: PrepareConfig | None = None) -> Path:
    cfg = (cfg or PrepareConfig()).validate()
    raw_dir, out_base = Path(raw_dir), Path(out_base)
    if not name or any(c in name for c in "/\\") or name.startswith("."):
        raise PrepareError(f"invalid dataset name {name!r}")
    final_dir = out_base / name
    if final_dir.exists():
        raise PrepareError(f"{final_dir} already exists; datasets are never overwritten. Choose another --name.")

    raw = read_raw_run(raw_dir)
    manifest_raw, experiments, readings = raw["manifest"], raw["experiments"], raw["readings"]
    for e in experiments.values():
        for minutes in (*cfg.path_points_min, *cfg.lookbacks_min):
            if minutes * 60 < 2 * e["telemetry_interval_s"]:
                raise PrepareError(f"{minutes} min is shorter than two telemetry intervals of {e['experiment_id']}")
    seed = manifest_raw["config"]["seed"] if cfg.split_seed is None else cfg.split_seed
    split, split_record = assign_splits(experiments, cfg, seed)

    out_base.mkdir(parents=True, exist_ok=True)
    tmp_dir = out_base / f".{name}.tmp-{os.getpid()}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir()
    try:
        dropped: Counter = Counter()
        skipped: Counter = Counter()
        n_raw = n_clean = 0
        samples: dict[str, list[dict]] = {s: [] for s in SPLITS}
        per_experiment: dict[str, int] = {}
        for exp_id, e in experiments.items():
            raw_rows = readings.get(exp_id, [])
            clean, d = clean_readings(raw_rows)
            dropped.update(d)
            n_raw += len(raw_rows)
            n_clean += len(clean)
            built, sk = build_samples(clean, start_pct=e["moisture_start_pct"], stop_pct=e["moisture_stop_pct"],
                                      interval_s=e["telemetry_interval_s"], cfg=cfg)
            skipped.update(sk)
            per_experiment[exp_id] = len(built)
            for row in built:
                row.update({
                    "experiment_id": exp_id, "scenario": e["scenario"], "split": split[exp_id], "seed": e["seed"],
                    "profile_id": e["profile_id"], "profile_version": e["profile_version"],
                    "moisture_start_pct": e["moisture_start_pct"], "moisture_stop_pct": e["moisture_stop_pct"],
                    "data_source": e["data_source"],
                })
                samples[split[exp_id]].append(row)

        columns = [*META_COLUMNS, *feature_columns(cfg), *target_columns(cfg)]
        for s in SPLITS:
            _write_csv(tmp_dir / f"{'validation' if s == 'validation' else s}.csv", columns, samples[s])

        exp_by_split = {s: [e for i, e in experiments.items() if split[i] == s] for s in SPLITS}
        empty = [s for s in SPLITS if not samples[s]]
        if empty:
            raise PrepareError(f"no samples in split(s): {', '.join(empty)}; the experiments are too short or too few")

        checks = {
            "no_experiment_in_more_than_one_split": len({r["experiment_id"] for s in SPLITS for r in samples[s]}) ==
                                                     sum(len({r["experiment_id"] for r in samples[s]}) for s in SPLITS),
            "every_sample_belongs_to_its_splits_experiments": all(split[r["experiment_id"]] == s for s in SPLITS for r in samples[s]),
            "every_sample_traces_to_a_raw_row": all("raw_seq" in r and r["experiment_id"] in experiments for s in SPLITS for r in samples[s]),
            "no_sample_without_complete_targets": all(None not in [r[c] for c in target_columns(cfg)
                                                                   if c not in ("minutes_to_start_threshold", "minutes_to_stop_threshold")]
                                                      for s in SPLITS for r in samples[s]),
            "no_null_features": all(None not in [r[c] for c in feature_columns(cfg)] for s in SPLITS for r in samples[s]),
            "scenarios_present_in_every_split": all({r["scenario"] for r in samples[s]} == {e["scenario"] for e in experiments.values()}
                                                    for s in SPLITS),
            "raw_checksums_verified": True,
        }
        failed = [k for k, ok in checks.items() if not ok]
        if failed:
            raise PrepareError(f"integrity checks failed: {', '.join(failed)}")

        horizons = cfg.ai_horizons_min
        summaries = {s: split_summary(samples[s], exp_by_split[s], horizons) for s in SPLITS}
        warnings = balance_warnings(samples["train"], {"validation": samples["validation"], "test": samples["test"]},
                                    exp_by_split, horizons)
        all_samples = [r for s in SPLITS for r in samples[s]]
        flags = coverage_flags(all_samples, list(experiments.values()), horizons)
        warnings += [f"coverage: {f}" for f in flags]
        if dropped:
            warnings.append(f"{sum(dropped.values())} raw readings were dropped by the quality policy: {dict(dropped)}")

        contract = feature_contract(cfg, name)
        (tmp_dir / "feature_contract.json").write_text(json.dumps(contract, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        splits_doc = {
            "method": "whole experiments, stratified by scenario in blocks; best of N seeded candidates by experiment-covariate balance (no labels used)",
            "seed": seed, "test_fraction": cfg.test_fraction, "val_fraction": cfg.val_fraction, "block_size": cfg.split_block_size,
            "selection": split_record,
            "experiments": {s: sorted(e["experiment_id"] for e in exp_by_split[s]) for s in SPLITS},
            "rule": "validation is for model selection and tuning; test is for the final evaluation only",
        }
        (tmp_dir / "splits.json").write_text(json.dumps(splits_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        report = {
            "dataset_version": name,
            "quality": {"raw_readings": n_raw, "clean_readings": n_clean, "dropped_readings": dict(sorted(dropped.items())),
                        "skipped_samples": dict(sorted(skipped.items())), "samples_per_experiment_min_max": [min(per_experiment.values()), max(per_experiment.values())]},
            "splits": summaries,
            "balance_and_coverage_warnings": warnings,
            "integrity_checks": checks,
            "experiment_phases": {
                "with_pump_transitions": sum(1 for e in experiments.values() if e["pump_transitions"]),
                "with_drying_phase": sum(1 for e in experiments.values() if e["has_drying_phase"]),
                "with_watering_phase": sum(1 for e in experiments.values() if e["has_watering_phase"]),
                "total": len(experiments),
            },
        }
        (tmp_dir / "preparation_report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        manifest = {
            "prepared_schema_version": PREPARED_SCHEMA_VERSION, "feature_contract_version": FEATURE_CONTRACT_VERSION,
            "generator_version": GENERATOR_VERSION, "dataset_version": name,
            "created_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "raw_source": {"dataset_version": manifest_raw["dataset_version"], "matrix_checksum": manifest_raw.get("matrix_checksum", ""),
                           "checksums_sha256": {n: manifest_raw["checksums_sha256"][n] for n in RAW_FILES},
                           "config": manifest_raw["config"]},
            "config": cfg.to_dict(),
            "counts": {"experiments": len(experiments), "raw_readings": n_raw, "clean_readings": n_clean,
                       **{f"{s}_samples": len(samples[s]) for s in SPLITS}},
            "split": {"method": splits_doc["method"], "seed": seed,
                      "experiment_counts": {s: len(exp_by_split[s]) for s in SPLITS}},
            "quality_policy_applied": {"dropped_readings": dict(dropped), "skipped_samples": dict(skipped)},
            "warnings": warnings, "integrity_checks": checks,
            "environment": {"python": platform.python_version()},
            "reproduce": "python -m ai_dataset_simulator.prepare --raw-run <raw run> --out <dir> --name <new name> "
                         "(same raw run + config => identical sample files)",
        }
        (tmp_dir / "DATASET_CARD.md").write_text(dataset_card(manifest), encoding="utf-8")
        manifest["checksums_sha256"] = {n: _sha256(tmp_dir / n) for n in OUTPUT_FILES}
        (tmp_dir / "prepared_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp_dir.rename(final_dir)
        return final_dir
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai_dataset_simulator.prepare", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raw-run", required=True, help="raw run directory (from --raw-only)")
    p.add_argument("--out", help="base output directory (default: the raw run's parent)")
    p.add_argument("--name", help="prepared dataset name (default: <raw run name>-prepared)")
    p.add_argument("--test-fraction", type=float)
    p.add_argument("--val-fraction", type=float)
    p.add_argument("--path-points", type=int, nargs="+")
    p.add_argument("--horizons", type=int, nargs="+", help="selectable ai_forecast_horizon_minutes values")
    p.add_argument("--lookbacks", type=int, nargs="+")
    args = p.parse_args(argv)
    try:
        raw_dir = Path(args.raw_run)
        defaults = PrepareConfig()
        cfg = PrepareConfig(
            path_points_min=tuple(args.path_points) if args.path_points else defaults.path_points_min,
            ai_horizons_min=tuple(args.horizons) if args.horizons else defaults.ai_horizons_min,
            lookbacks_min=tuple(args.lookbacks) if args.lookbacks else defaults.lookbacks_min,
            test_fraction=args.test_fraction if args.test_fraction is not None else defaults.test_fraction,
            val_fraction=args.val_fraction if args.val_fraction is not None else defaults.val_fraction,
        )
        path = prepare_dataset(raw_dir, args.out or raw_dir.parent, args.name or f"{raw_dir.name}-prepared", cfg)
    except (PrepareError, PrepareConfigError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    m = json.loads((path / "prepared_manifest.json").read_text(encoding="utf-8"))
    c = m["counts"]
    print(f"Prepared dataset written to {path}")
    print(f"experiments={c['experiments']} train={c['train_samples']} validation={c['validation_samples']} test={c['test_samples']}")
    if m["warnings"]:
        print(f"warnings: {len(m['warnings'])} (see DATASET_CARD.md)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
