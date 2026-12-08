"""Phase 01 of the AI hybrid rebuild plan: the standalone AI dataset simulator."""

import copy
import csv
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from ai_dataset_simulator.engine import run_experiment
from ai_dataset_simulator.features import build_samples, feature_columns, target_columns
from ai_dataset_simulator.matrix import ConfigError, DatasetConfig, plan_experiments
from ai_dataset_simulator.profile import InternalPlantProfile, ProfileValidationError, validate_profile_dict
from ai_dataset_simulator.writer import DatasetError, OUTPUT_FILES, build_dataset
from models.telemetry import Telemetry
from services import settings_service
from simulators.scenarios import SCENARIOS

BACKEND = Path(__file__).resolve().parents[1]
SMALL = DatasetConfig(experiments_per_scenario=3, duration_min=150)


def read_csv(path):
    with Path(path).open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    return build_dataset(SMALL, tmp_path_factory.mktemp("ds"), "run-a")


# ------------------------------------------------------------------ internal profile
GOOD = {"name": "p", "moisture_start_pct": 30, "moisture_stop_pct": 60, "sensor_freshness_s": 60,
        "max_runtime_s": 120, "min_off_s": 30, "manual_assist_start_grace_s": 60,
        "manual_assist_stop_grace_s": 30, "source": "default"}


@pytest.mark.parametrize("change", [
    {}, {"moisture_stop_pct": 30}, {"moisture_stop_pct": 20}, {"moisture_start_pct": 0},
    {"moisture_start_pct": 100}, {"moisture_stop_pct": 100}, {"moisture_stop_pct": 101},
    {"sensor_freshness_s": 4}, {"max_runtime_s": 0}, {"min_off_s": True}, {"daily_cap_s": 60},
    {"daily_cap_s": 600}, {"name": ""}, {"source": "bogus"}, {"surprise": 1}, {"plant_type": 5},
])
def test_validation_matches_the_backend_profile_contract(change):
    data = {**GOOD, **change}
    assert validate_profile_dict(data) == settings_service.validate_profile(data)


def test_profile_requires_stop_above_start_and_derive_makes_a_new_version():
    p = InternalPlantProfile("p1", 1, "n", 30, 60, 60, 300, 60, 60, 30).validate()
    with pytest.raises(ProfileValidationError):
        p.derive(moisture_stop_pct=25)
    q = p.derive(moisture_start_pct=25)
    assert (p.version, q.version, p.moisture_start_pct, q.moisture_start_pct) == (1, 2, 30, 25)


# ------------------------------------------------------------------ config & matrix
def test_fault_scenarios_are_not_allowed_in_the_training_dataset():
    with pytest.raises(ConfigError, match="reliability"):
        DatasetConfig(scenarios=("normal", "stale_sensor")).validate()
    with pytest.raises(ConfigError):
        DatasetConfig(scenarios=("nope",)).validate()


def test_matrix_is_reproducible_valid_and_diverse():
    cfg = DatasetConfig(experiments_per_scenario=6)
    a, b = plan_experiments(cfg), plan_experiments(cfg)
    assert a == b and plan_experiments(replace(cfg, seed=cfg.seed + 1)) != a
    assert len({s.experiment_id for s in a}) == len(a) == 30
    assert len({s.seed for s in a}) == len(a)
    assert all(not s.profile.errors() for s in a)
    assert len({s.profile.moisture_start_pct for s in a}) > 5 and len({s.profile.moisture_stop_pct for s in a}) > 5
    assert {s.evaporation_class for s in a} == {"slow", "medium", "fast"}
    assert {s.gain_class for s in a} == {"low", "medium", "high"}
    assert {s.noise_pct for s in a} >= {0.0, 0.05, 0.15}
    assert {s.initial_pump_state for s in a if s.scenario == "normal"} == {True, False}
    assert len({round(s.temperature_c) for s in a}) > 5


def test_scenarios_set_the_expected_physical_situation():
    specs = plan_experiments(DatasetConfig(experiments_per_scenario=4))
    for s in specs:
        p = s.profile
        if s.scenario == "auto_recommend_on":
            assert not s.initial_pump_state and p.moisture_start_pct < s.initial_moisture <= p.moisture_start_pct + 4.1
        if s.scenario == "auto_recommend_off":
            assert s.initial_pump_state and p.moisture_stop_pct - 6.1 <= s.initial_moisture < p.moisture_stop_pct
        if s.scenario == "watering":
            assert s.initial_pump_state


# ------------------------------------------------------------------ one experiment
def test_telemetry_is_complete_valid_v2_and_null_is_kept_as_null():
    res = run_experiment(plan_experiments(SMALL)[0])
    assert res.summary["rejected_messages"] == 0 and res.summary["timestamps_strictly_increasing"]
    for row in res.rows:
        assert row["schema_version"] == 2 and row["data_source"] == "simulator"
        assert row["device_id"] == "ai_dataset_sim_01"
        assert all(row[k] is not None for k in (
            "soil_moisture_pct", "soil_temperature_c", "soil_ec_us_cm", "soil_ph",
            "nitrogen_mg_kg", "phosphorus_mg_kg", "potassium_mg_kg", "timestamp"))
        assert isinstance(row["pump_state"], bool)


def test_experiments_are_deterministic_and_the_seed_matters():
    spec = plan_experiments(SMALL)[3]
    assert run_experiment(spec).rows == run_experiment(spec).rows
    assert run_experiment(replace(spec, seed=spec.seed + 1, noise_pct=0.4)).rows != run_experiment(spec).rows


def test_the_main_simulator_is_not_modified_by_a_run():
    before = copy.deepcopy({k: v.station for k, v in SCENARIOS.items()})
    for spec in plan_experiments(SMALL)[:6]:
        run_experiment(spec)
    assert {k: v.station for k, v in SCENARIOS.items()} == before


def test_pump_driver_respects_profile_protection_limits():
    for spec in plan_experiments(DatasetConfig(experiments_per_scenario=4, duration_min=240)):
        rows, p = run_experiment(spec).rows, spec.profile
        on_since, off_since = (rows[0]["timestamp"] if rows[0]["pump_state"] else None), None
        slack = spec.telemetry_interval_s + 2 * spec.interval_jitter_s
        for prev, cur in zip(rows, rows[1:]):
            if cur["pump_state"] and not prev["pump_state"]:
                if off_since is not None:
                    assert cur["timestamp"] - off_since >= p.min_off_s - slack
                on_since = cur["timestamp"]
            if prev["pump_state"] and not cur["pump_state"]:
                assert cur["timestamp"] - on_since <= p.max_runtime_s + 2 * slack
                off_since = cur["timestamp"]


def test_experiments_contain_drying_watering_and_transitions():
    results = [run_experiment(s) for s in plan_experiments(DatasetConfig(experiments_per_scenario=6))]
    both = [r for r in results if r.summary["has_drying_phase"] and r.summary["has_watering_phase"]]
    assert len(both) / len(results) >= 0.9
    assert sum(1 for r in results if r.summary["pump_transitions"] > 0) / len(results) >= 0.9


# ------------------------------------------------------------------ features & targets
def synthetic(moistures, pump=None, step=60):
    return [{"timestamp": 1000 + i * step, "soil_moisture_pct": m, "soil_temperature_c": 20.0,
             "pump_state": bool(pump[i]) if pump else False} for i, m in enumerate(moistures)]


CFG = DatasetConfig(horizons_min=(5, 10), primary_horizon_min=10, lookbacks_min=(3, 5), duration_min=60,
                    telemetry_interval_s=60, interval_jitter_s=0)


def test_features_never_use_future_readings():
    base = synthetic([50 - i * 0.5 for i in range(40)])
    for t_index in (10, 20, 25):
        changed = copy.deepcopy(base)
        for r in changed[t_index + 1:]:
            r["soil_moisture_pct"] = 99.0
            r["pump_state"] = True
        a = {s["timestamp"]: s for s in build_samples(base, start_pct=30, stop_pct=60, cfg=CFG)}
        b = {s["timestamp"]: s for s in build_samples(changed, start_pct=30, stop_pct=60, cfg=CFG)}
        ts = base[t_index]["timestamp"]
        for col in feature_columns(CFG):
            assert a[ts][col] == b[ts][col], col


def test_targets_come_from_the_real_future_and_thresholds_are_derived_from_it():
    moist = [60 - i for i in range(30)]  # falls 1 %/min
    out = {s["timestamp"]: s for s in build_samples(synthetic(moist), start_pct=45, stop_pct=70, cfg=CFG)}
    s = out[1000 + 6 * 60]  # moisture 54 now
    assert s["soil_moisture_pct"] == 54 and s["target_moisture_5m"] == 49 and s["target_moisture_10m"] == 44
    assert s["moisture_change_3m"] == -3 and s["moisture_rate_5m_pct_per_min"] == -1.0
    assert s["minutes_to_start_threshold_10m"] == 9.0 and s["label_watering_need_10m"] == 1  # 54 -> 45
    assert s["minutes_to_stop_threshold_10m"] is None and s["label_reaches_stop_10m"] == 0
    assert out[1000 + 18 * 60]["minutes_to_start_threshold_10m"] == 0.0  # already below the start threshold


def test_missing_future_or_past_readings_are_skipped_not_invented():
    rows = synthetic([50.0] * 30)
    samples = build_samples(rows, start_pct=30, stop_pct=60, cfg=CFG)
    stamps = {s["timestamp"] for s in samples}
    assert min(stamps) >= rows[5]["timestamp"] and max(stamps) <= rows[-1]["timestamp"] - 10 * 60
    gap = [r for r in rows if not 12 <= (r["timestamp"] - 1000) // 60 <= 25]  # 14 minutes without data
    gap_stamps = {s["timestamp"] for s in build_samples(gap, start_pct=30, stop_pct=60, cfg=CFG)}
    assert all(not (1000 + 12 * 60 <= t <= 1000 + 25 * 60) for t in gap_stamps)


def test_time_since_watering_and_pump_duration():
    pump = [1] * 5 + [0] * 25
    s = {x["timestamp"]: x for x in build_samples(synthetic([50.0] * 30, pump), start_pct=30, stop_pct=60, cfg=CFG)}
    x = s[1000 + 10 * 60]
    assert x["pump_state"] == 0 and x["minutes_since_last_watering"] == 6.0 and x["no_watering_in_history"] == 0
    assert x["pump_state_duration_min"] == 5.0 and x["pump_state_duration_censored"] == 0
    y = {x["timestamp"]: x for x in build_samples(synthetic([50.0] * 30), start_pct=30, stop_pct=60, cfg=CFG)}[1000 + 6 * 60]
    assert y["no_watering_in_history"] == 1 and y["pump_state_duration_censored"] == 1


# ------------------------------------------------------------------ files on disk
def test_one_run_writes_all_six_files(dataset):
    for name in OUTPUT_FILES:
        assert (dataset / name).is_file() and (dataset / name).stat().st_size > 0


def test_raw_data_is_complete_and_nothing_is_dropped(dataset):
    raw, exps = read_csv(dataset / "raw_telemetry.csv"), read_csv(dataset / "experiments.csv")
    manifest = json.loads((dataset / "dataset_manifest.json").read_text())
    assert len(raw) == manifest["counts"]["raw_messages"] == sum(int(e["messages_total"]) for e in exps)
    assert {r["valid"] for r in raw} == {"true"}
    for col in ("soil_moisture_pct", "soil_temperature_c", "soil_ec_us_cm", "soil_ph", "nitrogen_mg_kg",
                "phosphorus_mg_kg", "potassium_mg_kg", "pump_state", "timestamp", "device_id"):
        assert all(r[col] != "" for r in raw), col
    assert "nan" not in (dataset / "raw_telemetry.csv").read_text().lower()
    for r in raw[:50]:  # what is on disk is still a valid canonical telemetry message
        Telemetry.model_validate({
            "schema_version": int(r["schema_version"]), "device_id": r["device_id"], "timestamp": int(r["timestamp"]),
            "sensors": {k: float(r[k]) for k in ("soil_moisture_pct", "soil_temperature_c", "soil_ec_us_cm", "soil_ph",
                                                 "nitrogen_mg_kg", "phosphorus_mg_kg", "potassium_mg_kg")},
            "actuators": {"pump_state": r["pump_state"] == "true"}})


def test_no_experiment_leaks_between_train_and_test(dataset):
    train, test = read_csv(dataset / "train.csv"), read_csv(dataset / "test.csv")
    tr, te = {r["experiment_id"] for r in train}, {r["experiment_id"] for r in test}
    assert tr and te and not (tr & te)
    assert {r["split"] for r in train} == {"train"} and {r["split"] for r in test} == {"test"}
    exps = {e["experiment_id"]: e for e in read_csv(dataset / "experiments.csv")}
    assert {e for e, row in exps.items() if row["split"] == "test"} == te
    spans = lambda rows: {(int(r["timestamp"])) for r in rows}
    assert not (spans(train) & spans(test))  # windows cannot overlap: disjoint simulated time
    assert {r["scenario"] for r in test} == {r["scenario"] for r in train}  # every scenario is tested


def test_every_sample_is_traceable_to_experiment_and_profile_version(dataset):
    exps = {e["experiment_id"]: e for e in read_csv(dataset / "experiments.csv")}
    profiles = {p["experiment_id"]: p for p in json.loads((dataset / "profiles.json").read_text())["profiles"]}
    for r in read_csv(dataset / "train.csv") + read_csv(dataset / "test.csv"):
        e, p = exps[r["experiment_id"]], profiles[r["experiment_id"]]
        assert r["profile_id"] == e["profile_id"] == p["profile_id"]
        assert int(r["profile_version"]) == int(e["profile_version"]) == p["version"]
        assert float(r["moisture_start_pct"]) == p["moisture_start_pct"] < p["moisture_stop_pct"] == float(r["moisture_stop_pct"])
        assert e["seed"] == r["seed"]


def test_experiment_log_records_the_required_fields(dataset):
    required = {"experiment_id", "scenario", "seed", "profile_id", "profile_version", "moisture_start_pct",
                "moisture_stop_pct", "start_time_utc", "end_time_utc", "duration_s", "valid_messages",
                "rejected_messages", "rejection_reasons", "data_source", "evaporation_pct_per_min",
                "watering_gain_pct_per_min", "temperature_c", "noise_pct", "initial_pump_state"}
    assert required <= set(read_csv(dataset / "experiments.csv")[0])


def test_manifest_documents_the_run(dataset):
    m = json.loads((dataset / "dataset_manifest.json").read_text())
    assert all(m["integrity_checks"].values())
    assert m["config"]["seed"] == SMALL.seed and m["split"]["method"] and m["columns"]["features"]
    assert set(m["columns"]["features"]).isdisjoint({"moisture_start_pct", "moisture_stop_pct"})
    assert set(m["checksums_sha256"]) == set(OUTPUT_FILES) - {"dataset_manifest.json"}
    assert m["counts"]["train_samples"] == len(read_csv(dataset / "train.csv"))
    assert m["counts"]["test_samples"] == len(read_csv(dataset / "test.csv"))


def test_same_seed_gives_identical_data_and_other_seed_does_not(dataset, tmp_path):
    again = build_dataset(SMALL, tmp_path, "run-b")
    other = build_dataset(replace(SMALL, seed=SMALL.seed + 1), tmp_path, "run-c")
    sums = lambda d: json.loads((d / "dataset_manifest.json").read_text())["checksums_sha256"]
    assert sums(dataset) == sums(again) and sums(dataset) != sums(other)


def test_existing_datasets_are_never_overwritten(dataset):
    before = (dataset / "train.csv").read_bytes()
    with pytest.raises(DatasetError, match="never overwritten"):
        build_dataset(SMALL, dataset.parent, dataset.name)
    assert (dataset / "train.csv").read_bytes() == before


def test_failed_run_leaves_no_partial_folder(tmp_path):
    with pytest.raises(DatasetError):
        build_dataset(replace(SMALL, experiments_per_scenario=1), tmp_path, "bad")  # no test set possible
    assert list(tmp_path.iterdir()) == []


# ------------------------------------------------------------------ command line
def run_cli(*args, cwd=BACKEND):
    return subprocess.run([sys.executable, "-m", "ai_dataset_simulator", *args], cwd=cwd,
                          capture_output=True, text=True)


def test_single_command_generates_to_a_chosen_path(tmp_path):
    out = tmp_path / "chosen" / "place"
    proc = run_cli("--out", str(out), "--run-name", "r1", "--experiments-per-scenario", "3", "--duration-min", "150")
    assert proc.returncode == 0, proc.stderr
    assert {p.name for p in (out / "r1").iterdir()} == set(OUTPUT_FILES)
    again = run_cli("--out", str(out), "--run-name", "r1", "--experiments-per-scenario", "3", "--duration-min", "150")
    assert again.returncode == 2 and "never overwritten" in again.stderr


def test_cli_accepts_a_config_file_and_rejects_fault_scenarios(tmp_path):
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"seed": 5, "experiments_per_scenario": 3, "duration_min": 150}))
    assert run_cli("--config", str(cfg), "--out", str(tmp_path), "--run-name", "cfg").returncode == 0
    m = json.loads((tmp_path / "cfg" / "dataset_manifest.json").read_text())
    assert m["config"]["seed"] == 5
    bad = run_cli("--out", str(tmp_path), "--run-name", "x", "--scenarios", "burst")
    assert bad.returncode == 2 and "reliability" in bad.stderr


# ------------------------------------------------------------------ noise model (matrix 2.1)
def _quiet_spec(noise_model, noise, interval, seed=11):
    """A drying experiment in which the pump never starts, so the readings are pure physics + noise."""
    base = plan_experiments(DatasetConfig(experiments_per_scenario=3, duration_min=240, telemetry_interval_s=interval,
                                          interval_jitter_s=0, noise_model=noise_model))[3]  # a `drying` experiment
    profile = base.profile.derive(moisture_start_pct=3.0, moisture_stop_pct=99.0)
    return replace(base, profile=profile, seed=seed, noise_pct=noise, initial_moisture=90.0, evaporation_pct_per_min=0.05,
                   initial_pump_state=False, temperature_c=20.0, temperature_amplitude_c=0.0)


def _noise_increment_std(noise_model, interval, lag_min=1):
    """Std of how far the noise component moves in ``lag_min`` minutes (noisy run minus noise-free run)."""
    def run(noise):
        spec = replace(_quiet_spec(noise_model, noise, interval), initial_moisture=50.0)
        rows = run_experiment(spec).rows
        assert not any(r["pump_state"] for r in rows)
        return [r["soil_moisture_pct"] for r in rows]
    noisy, clean = run(0.4), run(0.0)
    dev = [a - b for a, b in zip(noisy, clean)]
    k = lag_min * 60 // interval
    inc = [dev[i + k] - dev[i] for i in range(len(dev) - k)]
    mean = sum(inc) / len(inc)
    return (sum((x - mean) ** 2 for x in inc) / len(inc)) ** 0.5


def test_measurement_noise_does_not_depend_on_the_telemetry_interval():
    """A reading's noise is the same whether the station reports every 5 s or every 60 s (about 0.4 * sqrt(2) = 0.57 per minute here)."""
    for interval in (5, 60):
        assert 0.4 < _noise_increment_std("measurement", interval) < 0.75, interval


def test_state_noise_random_walk_grows_with_the_number_of_steps():
    """Documents WHY the main simulator's noise cannot be compared across publishing intervals."""
    assert _noise_increment_std("state", 5) > 2.5 * _noise_increment_std("state", 60)


def test_measurement_readings_have_the_firmware_resolution_and_stay_valid():
    spec = replace(plan_experiments(DatasetConfig(experiments_per_scenario=3, noise_model="measurement"))[0], noise_pct=0.4)
    res = run_experiment(spec)
    assert res.summary["rejected_messages"] == 0
    assert all(abs(r["soil_moisture_pct"] * 10 - round(r["soil_moisture_pct"] * 10)) < 1e-6 for r in res.rows)
    assert run_experiment(spec).rows == res.rows  # still reproducible


def test_noise_model_is_validated_and_recorded():
    with pytest.raises(ConfigError):
        DatasetConfig(noise_model="loud").validate()
    assert {s.noise_model for s in plan_experiments(DatasetConfig(experiments_per_scenario=2, noise_model="measurement"))} == {"measurement"}
