"""Builds a full dataset run and writes it to disk (plan sections 3.5, 3.6, 7)."""

from __future__ import annotations

import csv
import hashlib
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

import numpy

from ai_dataset_simulator import DATA_SOURCE, DATASET_SCHEMA_VERSION, GENERATOR_VERSION
from ai_dataset_simulator.engine import RAW_COLUMNS, ExperimentResult, run_experiment
from ai_dataset_simulator.features import META_COLUMNS, build_samples, feature_columns, target_columns
from ai_dataset_simulator.matrix import MATRIX_VERSION, DatasetConfig, ExperimentSpec, matrix_checksum, plan_experiments

OUTPUT_FILES = ("raw_telemetry.csv", "train.csv", "test.csv", "experiments.csv", "profiles.json", "dataset_manifest.json")

EXPERIMENT_COLUMNS = (
    "experiment_id", "scenario", "split", "seed", "data_source", "profile_id", "profile_version",
    "moisture_start_pct", "moisture_stop_pct", "max_runtime_s", "min_off_s", "daily_cap_s",
    "initial_moisture_pct", "initial_pump_state", "evaporation_class", "evaporation_pct_per_min",
    "gain_class", "watering_gain_pct_per_min", "temperature_c", "temperature_amplitude_c",
    "temperature_period_min", "noise_pct", "noise_model", "soil_ph", "soil_ec_us_cm", "nitrogen_mg_kg",
    "phosphorus_mg_kg", "potassium_mg_kg", "telemetry_interval_s", "interval_jitter_s", "device_id",
    "pump_driver", "start_time_utc", "end_time_utc", "start_epoch", "end_epoch", "duration_s",
    "messages_total", "valid_messages", "rejected_messages", "rejection_reasons",
    "pump_transitions", "pump_on_events", "pump_stop_reasons", "drying_seconds", "watering_seconds",
    "has_drying_phase", "has_watering_phase", "min_moisture_pct", "max_moisture_pct",
    "sample_count", "validation_ok",
)


class DatasetError(RuntimeError):
    pass


def _cell(value: Any) -> Any:
    if value is None:
        return ""            # null stays empty, never 0 / "nan"
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def _write_csv(path: Path, columns: tuple[str, ...] | list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(columns)
        for row in rows:
            writer.writerow([_cell(row.get(c)) for c in columns])


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _utc(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def split_experiments(specs: list[ExperimentSpec], cfg: DatasetConfig) -> dict[str, str]:
    """Whole experiments go to train OR test, stratified by scenario (plan 3.6)."""
    rng = random.Random(f"{cfg.effective_split_seed}:split")
    by_scenario: dict[str, list[str]] = defaultdict(list)
    for s in specs:
        by_scenario[s.scenario].append(s.experiment_id)
    assignment: dict[str, str] = {}
    for scenario in cfg.scenarios:
        ids = list(by_scenario[scenario])
        rng.shuffle(ids)
        n_test = round(len(ids) * cfg.test_fraction)
        if len(ids) >= 2:
            n_test = min(max(n_test, 1), len(ids) - 1)
        else:
            n_test = 0
        for i, exp_id in enumerate(ids):
            assignment[exp_id] = "test" if i < n_test else "train"
    return assignment


def _integrity_checks(
    results: list[ExperimentResult], split: dict[str, str], train: list[dict], test: list[dict],
    with_samples: bool = True,
) -> dict[str, bool]:
    train_ids = {r["experiment_id"] for r in train}
    test_ids = {r["experiment_id"] for r in test}
    known = {r.spec.experiment_id for r in results}
    spans = sorted((r.summary["start_epoch"], r.summary["end_epoch"]) for r in results)
    checks = {
        "no_experiment_in_both_train_and_test": not (train_ids & test_ids),
        "train_samples_only_from_train_experiments": all(split[e] == "train" for e in train_ids),
        "test_samples_only_from_test_experiments": all(split[e] == "test" for e in test_ids),
        "all_samples_map_to_an_experiment": (train_ids | test_ids) <= known,
        "timestamps_strictly_increasing_in_every_experiment": all(
            r.summary["timestamps_strictly_increasing"] for r in results),
        "experiment_time_spans_do_not_overlap": all(a[1] < b[0] for a, b in zip(spans, spans[1:])),
        "train_and_test_not_empty": bool(train) and bool(test),
    }
    if not with_samples:  # raw-only run: only the checks that do not involve samples apply
        keep = ("timestamps_strictly_increasing_in_every_experiment", "experiment_time_spans_do_not_overlap")
        checks = {k: v for k, v in checks.items() if k in keep}
    return checks


RAW_ONLY_FILES = ("raw_telemetry.csv", "experiments.csv", "profiles.json", "dataset_manifest.json")


def build_dataset(cfg: DatasetConfig, out_base: Path | str, run_name: str, *, with_samples: bool = True) -> Path:
    """Generate a dataset into ``<out_base>/<run_name>``. Never overwrites an existing run.

    ``with_samples=False`` writes only the raw layer (raw telemetry, experiments, profiles, manifest); the final
    train/validation/test files are then produced by ``ai_dataset_simulator.prepare`` (plan stage 05).
    """
    cfg.validate()
    out_base = Path(out_base)
    if not run_name or any(c in run_name for c in "/\\") or run_name.startswith("."):
        raise DatasetError(f"invalid run name {run_name!r}")
    final_dir = out_base / run_name
    if final_dir.exists():
        raise DatasetError(f"{final_dir} already exists; datasets are never overwritten. Choose another --run-name.")
    out_base.mkdir(parents=True, exist_ok=True)
    tmp_dir = out_base / f".{run_name}.tmp-{os.getpid()}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir()

    try:
        specs = plan_experiments(cfg)
        results = [run_experiment(s) for s in specs]
        split = split_experiments(specs, cfg) if with_samples else {sp.experiment_id: "" for sp in specs}

        raw_rows: list[dict] = []
        train: list[dict] = []
        test: list[dict] = []
        sample_counts: Counter[str] = Counter()
        for res in results:
            spec = res.spec
            raw_rows.extend(res.rows)
            samples = build_samples(
                res.valid_rows(), start_pct=spec.profile.moisture_start_pct,
                stop_pct=spec.profile.moisture_stop_pct, cfg=cfg) if with_samples else []
            sample_counts[spec.experiment_id] = len(samples)
            for s in samples:
                s.update({
                    "experiment_id": spec.experiment_id, "scenario": spec.scenario,
                    "split": split[spec.experiment_id], "seed": spec.seed,
                    "profile_id": spec.profile.profile_id, "profile_version": spec.profile.version,
                    "moisture_start_pct": spec.profile.moisture_start_pct,
                    "moisture_stop_pct": spec.profile.moisture_stop_pct, "data_source": DATA_SOURCE,
                })
                (train if split[spec.experiment_id] == "train" else test).append(s)

        checks = _integrity_checks(results, split, train, test, with_samples)
        failed = [name for name, ok in checks.items() if not ok]
        if failed:
            raise DatasetError(f"integrity checks failed: {', '.join(failed)}")

        feats, targs = feature_columns(cfg), target_columns(cfg)
        sample_columns = [*META_COLUMNS, *feats, *targs]
        _write_csv(tmp_dir / "raw_telemetry.csv", RAW_COLUMNS, raw_rows)
        if with_samples:
            _write_csv(tmp_dir / "train.csv", sample_columns, train)
            _write_csv(tmp_dir / "test.csv", sample_columns, test)

        exp_rows = []
        for res in results:
            sp, sm, pr = res.spec, res.summary, res.spec.profile
            exp_rows.append({
                "experiment_id": sp.experiment_id, "scenario": sp.scenario, "split": split[sp.experiment_id],
                "seed": sp.seed, "data_source": DATA_SOURCE, "profile_id": pr.profile_id,
                "profile_version": pr.version, "moisture_start_pct": pr.moisture_start_pct,
                "moisture_stop_pct": pr.moisture_stop_pct, "max_runtime_s": pr.max_runtime_s,
                "min_off_s": pr.min_off_s, "daily_cap_s": pr.daily_cap_s,
                "initial_moisture_pct": sp.initial_moisture, "initial_pump_state": sp.initial_pump_state,
                "evaporation_class": sp.evaporation_class, "evaporation_pct_per_min": sp.evaporation_pct_per_min,
                "gain_class": sp.gain_class, "watering_gain_pct_per_min": sp.watering_gain_pct_per_min,
                "temperature_c": sp.temperature_c, "temperature_amplitude_c": sp.temperature_amplitude_c,
                "temperature_period_min": sp.temperature_period_min, "noise_pct": sp.noise_pct, "noise_model": sp.noise_model,
                "soil_ph": sp.ph, "soil_ec_us_cm": sp.ec_us_cm, "nitrogen_mg_kg": sp.npk[0],
                "phosphorus_mg_kg": sp.npk[1], "potassium_mg_kg": sp.npk[2],
                "telemetry_interval_s": sp.telemetry_interval_s, "interval_jitter_s": sp.interval_jitter_s,
                "device_id": sp.device_id, "pump_driver": sp.pump_driver,
                "start_time_utc": _utc(sm["start_epoch"]), "end_time_utc": _utc(sm["end_epoch"]),
                "start_epoch": sm["start_epoch"], "end_epoch": sm["end_epoch"], "duration_s": sm["duration_s"],
                "messages_total": sm["messages_total"], "valid_messages": sm["valid_messages"],
                "rejected_messages": sm["rejected_messages"],
                "rejection_reasons": json.dumps(sm["rejection_reasons"], sort_keys=True),
                "pump_transitions": sm["pump_transitions"], "pump_on_events": sm["pump_on_events"],
                "pump_stop_reasons": json.dumps(sm["pump_stop_reasons"], sort_keys=True),
                "drying_seconds": sm["drying_seconds"], "watering_seconds": sm["watering_seconds"],
                "has_drying_phase": sm["has_drying_phase"], "has_watering_phase": sm["has_watering_phase"],
                "min_moisture_pct": sm["min_moisture_pct"], "max_moisture_pct": sm["max_moisture_pct"],
                "sample_count": sample_counts[sp.experiment_id],
                "validation_ok": sm["timestamps_strictly_increasing"] and sm["messages_total"] == len(res.rows),
            })
        _write_csv(tmp_dir / "experiments.csv", EXPERIMENT_COLUMNS, exp_rows)

        profiles = {
            "note": "Simulation-only experiment profiles. Values are simulator experiment values, "
                    "not agronomic recommendations. They never touch the backend's real plant profile.",
            "profiles": [{**r.spec.profile.to_dict(), "experiment_id": r.spec.experiment_id} for r in results],
        }
        (tmp_dir / "profiles.json").write_text(json.dumps(profiles, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        coverage_warnings = [
            f"{r.spec.experiment_id} ({r.spec.scenario}): no pump transitions"
            for r in results if r.summary["pump_transitions"] == 0
        ] + [
            f"{r.spec.experiment_id} ({r.spec.scenario}): missing drying or watering phase"
            for r in results if not (r.summary["has_drying_phase"] and r.summary["has_watering_phase"])
        ]
        per_scenario = {
            sc: {
                "experiments": sum(1 for s in specs if s.scenario == sc),
                "train_experiments": sum(1 for s in specs if s.scenario == sc and split[s.experiment_id] == "train"),
                "test_experiments": sum(1 for s in specs if s.scenario == sc and split[s.experiment_id] == "test"),
            } for sc in cfg.scenarios
        }
        manifest = {
            "dataset_schema_version": DATASET_SCHEMA_VERSION,
            "matrix_version": MATRIX_VERSION,
            "generator_version": GENERATOR_VERSION,
            "dataset_version": run_name,
            "created_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "data_source": DATA_SOURCE,
            "telemetry_schema_version": 2,
            "config": cfg.to_dict(),
            "clock": "simulated (no wall clock); each experiment has its own non-overlapping time span",
            "pump_driver": "sim_hysteresis_driver: stand-in honouring profile thresholds, max_runtime_s, "
                           "min_off_s, daily_cap_s. Not the backend Pump Controller; not a model target.",
            "split": None if not with_samples else {
                "method": "whole experiments, stratified by scenario, seeded shuffle",
                "split_seed": cfg.effective_split_seed,
                "test_fraction": cfg.test_fraction,
                "train_experiments": sorted(e for e, s in split.items() if s == "train"),
                "test_experiments": sorted(e for e, s in split.items() if s == "test"),
            },
            "counts": {
                "experiments": len(results),
                "raw_messages": len(raw_rows),
                "valid_messages": sum(r.summary["valid_messages"] for r in results),
                "rejected_messages": sum(r.summary["rejected_messages"] for r in results),
                "train_samples": len(train),
                "test_samples": len(test),
                "per_scenario": per_scenario,
            },
            "columns": {
                "metadata": list(META_COLUMNS), "features": feats, "targets": targs,
                "group_column": "experiment_id",
                "note": "Only `features` are model inputs. Thresholds are metadata for threshold targets and "
                        "the decision layer (plan 7.3). Final feature set is confirmed in phase 05.",
            },
            "definitions": {
                "primary_horizon_min": cfg.primary_horizon_min,
                "target_moisture_Hm": "moisture of the first reading at or after t+H, within tolerance; never interpolated",
                "tolerance_s": cfg.tolerance_s,
                "minutes_to_*_threshold": "first reading in [t, t+primary horizon] reaching the threshold; blank = not reached (censored)",
                "label_watering_need": "1 if observed moisture <= moisture_start_pct at some reading in [t, t+primary horizon]",
                "minutes_since_last_watering": "minutes since pump_state was last observed ON; censored at elapsed time when never ON",
                "samples_skipped_when": "a lookback reading or the primary-horizon target is unavailable",
            },
            "integrity_checks": checks,
            "coverage_warnings": coverage_warnings,
            "checksums_sha256": {name: _sha256(tmp_dir / name) for name in (OUTPUT_FILES if with_samples else RAW_ONLY_FILES)
                                 if name != "dataset_manifest.json"},
            "layer": "raw+preliminary-samples" if with_samples else "raw-only",
            "matrix_checksum": matrix_checksum(specs),
            "environment": {"python": platform.python_version(), "numpy": numpy.__version__},
            "reproduce": "python -m ai_dataset_simulator --config <this config> (same seed + config => identical data files)",
            "disclaimer": "Simulator data does not prove agronomic efficiency; validate on documented real sensor data.",
        }
        (tmp_dir / "dataset_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        tmp_dir.rename(final_dir)
        return final_dir
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
