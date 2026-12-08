"""AI plan stages 04 and 05: reproducible experiment matrix and the prepared train/validation/test dataset."""

import copy
import csv
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from ai_dataset_simulator.matrix import MATRIX_VERSION, DatasetConfig, matrix_checksum, plan_experiments
from ai_dataset_simulator.prepare import (
    OUTPUT_FILES, PrepareError, assign_splits, imbalance_score, prepare_dataset, read_raw_run,
)
from ai_dataset_simulator.samples import (
    PrepareConfig, build_samples, clean_readings, feature_columns, target_columns,
)
from ai_dataset_simulator.writer import RAW_ONLY_FILES, _sha256, build_dataset

BACKEND = Path(__file__).resolve().parents[1]
RAW_CFG = DatasetConfig(experiments_per_scenario=6)


def read_csv(path):
    with Path(path).open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    base = tmp_path_factory.mktemp("stage05")
    raw = build_dataset(RAW_CFG, base, "raw", with_samples=False)
    prepared = prepare_dataset(raw, base, "prepared")
    return raw, prepared, base


# ------------------------------------------------------------------ stage 04: the matrix
def test_matrix_fingerprint_is_reproducible_and_sensitive_to_the_config():
    a, b = plan_experiments(RAW_CFG), plan_experiments(RAW_CFG)
    assert matrix_checksum(a) == matrix_checksum(b)
    assert matrix_checksum(plan_experiments(replace(RAW_CFG, seed=RAW_CFG.seed + 1))) != matrix_checksum(a)
    assert matrix_checksum(plan_experiments(replace(RAW_CFG, experiments_per_scenario=7))) != matrix_checksum(a)


def test_matrix_v2_covers_wet_and_dry_starts_and_wide_thresholds():
    specs = plan_experiments(DatasetConfig(experiments_per_scenario=12))
    initial = [s.initial_moisture for s in specs]
    assert min(initial) < 15 and max(initial) > 85
    starts = [s.profile.moisture_start_pct for s in specs]
    stops = [s.profile.moisture_stop_pct for s in specs]
    assert min(starts) < 25 and max(starts) > 45 and max(stops) > 80
    assert all(s.profile.moisture_start_pct < s.profile.moisture_stop_pct <= 95 for s in specs)
    assert {s.profile.max_runtime_s for s in specs} >= {300, 900, 3600}
    assert MATRIX_VERSION == "2.1"


def test_raw_only_run_has_no_samples_and_records_the_matrix(runs):
    raw, _, _ = runs
    assert {p.name for p in raw.iterdir()} == set(RAW_ONLY_FILES)
    m = json.loads((raw / "dataset_manifest.json").read_text())
    assert m["layer"] == "raw-only" and m["matrix_version"] == MATRIX_VERSION
    assert m["matrix_checksum"] == matrix_checksum(plan_experiments(RAW_CFG)) and m["split"] is None
    assert all(m["integrity_checks"].values())


def test_plan_only_prints_the_fingerprint_without_writing_anything(tmp_path):
    proc = subprocess.run([sys.executable, "-m", "ai_dataset_simulator", "--plan-only", "--out", str(tmp_path),
                           "--experiments-per-scenario", "6"], cwd=BACKEND, capture_output=True, text=True)
    assert proc.returncode == 0 and matrix_checksum(plan_experiments(RAW_CFG)) in proc.stdout
    assert list(tmp_path.iterdir()) == []


# ------------------------------------------------------------------ stage 05: quality policy
def reading(seq, ts, moisture=50.0, pump=False, **over):
    row = {"seq": seq, "device_id": "d", "timestamp": ts, "soil_moisture_pct": moisture, "soil_temperature_c": 20.0,
           "soil_ec_us_cm": 1000.0, "soil_ph": 6.5, "nitrogen_mg_kg": 1.0, "phosphorus_mg_kg": 1.0,
           "potassium_mg_kg": 1.0, "pump_state": pump, "valid": True}
    row.update(over)
    return row


def test_quality_policy_drops_invalid_duplicate_stale_and_out_of_range_readings():
    rows = [reading(0, 100), reading(1, 160), reading(2, 160), reading(3, 130), reading(4, 220, valid=False),
            reading(5, 280, soil_moisture_pct=100.5), reading(6, 340, soil_ph=None), reading(7, 400, pump_state=None),
            reading(8, 460, soil_ec_us_cm=None), reading(9, 520, soil_moisture_pct=40.0)]
    kept, dropped = clean_readings(rows)
    assert [r["seq"] for r in kept] == [0, 1, 8, 9]  # null EC is allowed; everything else listed is dropped
    assert dict(dropped) == {"duplicate": 1, "out_of_order_or_stale": 1, "rejected_by_ingestion_validation": 1,
                             "out_of_range": 1, "missing_required_field": 2}


CFG = PrepareConfig(path_points_min=(2, 4), ai_horizons_min=(2, 4), lookbacks_min=(2,), split_block_size=5)


def series(moisture, pump=None, step=60):
    return [reading(i, 1000 + i * step, m, bool(pump[i]) if pump else False) for i, m in enumerate(moisture)]


def test_targets_labels_and_censoring_follow_the_documented_definitions():
    rows = series([60 - i for i in range(20)])  # falls 1 %/min
    samples, skipped = build_samples(rows, start_pct=52.0, stop_pct=70.0, interval_s=60, cfg=CFG)
    by_ts = {s["timestamp"]: s for s in samples}
    s = by_ts[1000 + 3 * 60]  # moisture 57
    assert s["soil_moisture_pct"] == 57 and s["target_moisture_2m"] == 55 and s["target_moisture_4m"] == 53
    assert s["minutes_to_start_threshold"] is None and s["start_threshold_crossed"] == 0  # 53 > 52 inside the 4-min window
    assert s["label_watering_need_2m"] == 0 and s["label_watering_need_4m"] == 0
    s = by_ts[1000 + 6 * 60]  # moisture 54: reaches 52 in 2 min
    assert s["minutes_to_start_threshold"] == 2.0 and s["label_watering_need_2m"] == 1
    assert s["at_or_below_start_now"] == 0 and s["minutes_to_stop_threshold"] is None
    s = by_ts[1000 + 10 * 60]  # already below the start threshold
    assert s["at_or_below_start_now"] == 1 and s["minutes_to_start_threshold"] == 0.0 and s["label_watering_need_2m"] == 1
    assert s["observation_window_min"] == 4
    assert skipped["insufficient_history"] == 2 and skipped["missing_future_reading"] == 4


def test_features_never_depend_on_later_readings():
    base = series([50 - 0.4 * i for i in range(30)])
    ref = {s["timestamp"]: s for s in build_samples(base, start_pct=30, stop_pct=60, interval_s=60, cfg=CFG)[0]}
    for cut in (8, 15, 22):
        changed = copy.deepcopy(base)
        for r in changed[cut + 1:]:
            r["soil_moisture_pct"], r["pump_state"], r["soil_temperature_c"] = 99.0, True, 70.0
        got = {s["timestamp"]: s for s in build_samples(changed, start_pct=30, stop_pct=60, interval_s=60, cfg=CFG)[0]}
        ts = base[cut]["timestamp"]
        for col in feature_columns(CFG):
            assert got[ts][col] == ref[ts][col], col


def test_a_gap_never_produces_invented_readings_or_samples_that_span_it():
    rows = [r for r in series([50.0] * 40) if not 10 <= r["seq"] <= 19]  # 10 minutes without data
    samples, skipped = build_samples(rows, start_pct=30, stop_pct=60, interval_s=60, cfg=CFG)
    stamps = {s["timestamp"] for s in samples}
    assert all(t in {r["timestamp"] for r in rows} for t in stamps)          # only real reading times
    for s in samples:  # no sample whose lookback or future window falls into the hole
        assert not (1000 + 10 * 60 <= s["timestamp"] - 2 * 60 <= 1000 + 19 * 60 and s["timestamp"] < 1000 + 20 * 60)
        assert not (s["timestamp"] + 4 * 60 > 1000 + 9 * 60 and s["timestamp"] < 1000 + 10 * 60)
    assert skipped["missing_future_reading"] >= 4 and skipped["insufficient_history"] >= 2


# ------------------------------------------------------------------ stage 05: the prepared dataset
def test_all_documents_and_three_splits_are_written(runs):
    _, prepared, _ = runs
    assert {p.name for p in prepared.iterdir()} == set(OUTPUT_FILES) | {"prepared_manifest.json"}
    m = json.loads((prepared / "prepared_manifest.json").read_text())
    assert all(m["integrity_checks"].values())
    for name, digest in m["checksums_sha256"].items():
        assert _sha256(prepared / name) == digest
    assert m["counts"]["train_samples"] == len(read_csv(prepared / "train.csv"))
    assert m["counts"]["validation_samples"] == len(read_csv(prepared / "validation.csv"))
    assert m["counts"]["test_samples"] == len(read_csv(prepared / "test.csv"))


def test_whole_experiments_never_cross_splits_and_every_scenario_is_in_every_split(runs):
    _, prepared, _ = runs
    sets = {s: read_csv(prepared / f"{s}.csv") for s in ("train", "validation", "test")}
    ids = {s: {r["experiment_id"] for r in rows} for s, rows in sets.items()}
    assert not (ids["train"] & ids["validation"]) and not (ids["train"] & ids["test"]) and not (ids["validation"] & ids["test"])
    for s, rows in sets.items():
        assert {r["split"] for r in rows} == {s}
        assert {r["scenario"] for r in rows} == {"normal", "drying", "watering", "auto_recommend_on", "auto_recommend_off"}
    doc = json.loads((prepared / "splits.json").read_text())
    assert {s: set(v) for s, v in doc["experiments"].items()} == ids
    assert "test" in doc["rule"] and doc["selection"]["imbalance_score_chosen"] <= doc["selection"]["imbalance_score_first_candidate"]


def test_every_sample_traces_back_to_its_raw_row_experiment_and_profile(runs):
    raw, prepared, _ = runs
    raw_rows = {(r["experiment_id"], int(r["seq"])): r for r in read_csv(raw / "raw_telemetry.csv")}
    exps = {e["experiment_id"]: e for e in read_csv(raw / "experiments.csv")}
    profiles = {p["experiment_id"]: p for p in json.loads((raw / "profiles.json").read_text())["profiles"]}
    for split in ("train", "validation", "test"):
        for r in read_csv(prepared / f"{split}.csv")[::25]:
            src = raw_rows[(r["experiment_id"], int(r["raw_seq"]))]
            assert src["timestamp"] == r["timestamp"] and float(src["soil_moisture_pct"]) == float(r["soil_moisture_pct"])
            assert (src["pump_state"] == "true") == bool(int(r["pump_state"]))
            e, p = exps[r["experiment_id"]], profiles[r["experiment_id"]]
            assert r["profile_id"] == e["profile_id"] == p["profile_id"] and int(r["profile_version"]) == p["version"]
            assert float(r["moisture_start_pct"]) == p["moisture_start_pct"] and r["seed"] == e["seed"]
            assert r["data_source"] == "simulator"


def test_future_targets_match_the_raw_future_readings(runs):
    raw, prepared, _ = runs
    series_by_exp = {}
    for r in read_csv(raw / "raw_telemetry.csv"):
        series_by_exp.setdefault(r["experiment_id"], []).append((int(r["timestamp"]), float(r["soil_moisture_pct"])))
    for r in read_csv(prepared / "validation.csv")[::40]:
        t = int(r["timestamp"])
        future = [m for ts, m in series_by_exp[r["experiment_id"]] if ts >= t + 30 * 60]
        assert float(r["target_moisture_30m"]) == future[0]


def test_no_nulls_in_features_and_complete_path_targets(runs):
    _, prepared, _ = runs
    cfg = PrepareConfig()
    for split in ("train", "validation", "test"):
        for r in read_csv(prepared / f"{split}.csv"):
            for c in feature_columns(cfg) + [t for t in target_columns(cfg) if not t.startswith("minutes_to_")]:
                assert r[c] != "", (split, c)
            assert (r["minutes_to_start_threshold"] == "") == (r["start_threshold_crossed"] == "0")
            assert (r["minutes_to_stop_threshold"] == "") == (r["stop_threshold_crossed"] == "0")


def test_model_inputs_follow_the_feature_contract(runs):
    _, prepared, _ = runs
    contract = json.loads((prepared / "feature_contract.json").read_text())
    features = [f["name"] for f in contract["features"]]
    header = read_csv(prepared / "train.csv")[0].keys()
    assert features == feature_columns(PrepareConfig()) and set(features) <= set(header)
    assert all(not f["uses_future_data"] and not f["null_allowed"] for f in contract["features"])
    banned = {"soil_ph", "soil_ec_us_cm", "nitrogen_mg_kg", "phosphorus_mg_kg", "potassium_mg_kg",
              "plant_type", "growth_stage", "soil_type", "growing_context"}
    assert not (banned & set(header))                                   # raw-only metrics never leak into samples
    assert not ({"moisture_start_pct", "moisture_stop_pct"} & set(features))  # thresholds are metadata, not inputs
    assert {"moisture_start_pct", "moisture_stop_pct"} <= set(contract["metadata_columns"])
    assert contract["time_rules"]["ai_forecast_horizon_minutes_options"] == [15, 30, 60]


def test_preparation_is_reproducible_and_never_overwrites(runs):
    raw, prepared, base = runs
    again = prepare_dataset(raw, base, "prepared-again")
    for name in ("train.csv", "validation.csv", "test.csv", "splits.json"):
        assert _sha256(prepared / name) == _sha256(again / name), name
    for name in ("feature_contract.json", "preparation_report.json"):  # identical except for the dataset's own name
        a, b = (json.loads((d / name).read_text()) for d in (prepared, again))
        a.pop("dataset_version"), b.pop("dataset_version")
        assert a == b, name
    before = (prepared / "train.csv").read_bytes()
    with pytest.raises(PrepareError, match="never overwritten"):
        prepare_dataset(raw, base, "prepared")
    assert (prepared / "train.csv").read_bytes() == before


def test_the_raw_layer_is_untouched_by_preparation(runs):
    raw, _, _ = runs
    m = json.loads((raw / "dataset_manifest.json").read_text())
    assert {n: _sha256(raw / n) for n in m["checksums_sha256"]} == m["checksums_sha256"]


def test_a_tampered_raw_file_or_a_non_raw_folder_is_refused(runs, tmp_path):
    raw, _, _ = runs
    copy_dir = tmp_path / "raw-copy"
    copy_dir.mkdir()
    for p in raw.iterdir():
        (copy_dir / p.name).write_bytes(p.read_bytes())
    with (copy_dir / "raw_telemetry.csv").open("a") as fh:
        fh.write("tampered\n")
    with pytest.raises(PrepareError, match="checksum"):
        prepare_dataset(copy_dir, tmp_path, "x")
    with pytest.raises(PrepareError, match="not a raw run"):
        prepare_dataset(tmp_path, tmp_path, "y")
    assert not (tmp_path / "x").exists() and not list(tmp_path.glob(".*tmp*"))


def test_too_few_experiments_to_fill_every_split_fails_cleanly(tmp_path):
    raw = build_dataset(replace(RAW_CFG, experiments_per_scenario=2, duration_min=120), tmp_path, "tiny", with_samples=False)
    with pytest.raises(PrepareError, match="too few"):
        prepare_dataset(raw, tmp_path, "tiny-prepared")
    assert not (tmp_path / "tiny-prepared").exists()


def test_split_assignment_is_deterministic_and_balanced_by_search(runs):
    raw, _, _ = runs
    exps = read_raw_run(raw)["experiments"]
    cfg = PrepareConfig()
    a1, rec1 = assign_splits(exps, cfg, seed=7)
    a2, rec2 = assign_splits(exps, cfg, seed=7)
    assert a1 == a2 and rec1 == rec2
    assert imbalance_score(a1, exps) <= rec1["imbalance_score_first_candidate"]
    assert assign_splits(exps, cfg, seed=8)[0] != a1


def test_prepare_command_line(runs, tmp_path):
    raw, _, _ = runs
    ok = subprocess.run([sys.executable, "-m", "ai_dataset_simulator.prepare", "--raw-run", str(raw), "--out",
                         str(tmp_path), "--name", "cli"], cwd=BACKEND, capture_output=True, text=True)
    assert ok.returncode == 0 and (tmp_path / "cli" / "DATASET_CARD.md").is_file()
    again = subprocess.run([sys.executable, "-m", "ai_dataset_simulator.prepare", "--raw-run", str(raw), "--out",
                            str(tmp_path), "--name", "cli"], cwd=BACKEND, capture_output=True, text=True)
    assert again.returncode == 2 and "never overwritten" in again.stderr
