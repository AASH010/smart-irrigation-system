"""Tests for the stage 06 pipeline: comparison rule, artifact integrity, inference safety and the one-time test evaluation."""

import ast
import copy
import json
import subprocess
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest

from soil_moisture_forecaster import HORIZONS_MIN, compare, evaluate_final, train as train_mod
from soil_moisture_forecaster.artifact import ArtifactError, Forecaster, InputError, verify_artifact
from soil_moisture_forecaster.data import DatasetError, load_split, sha256, strided, verify
from soil_moisture_forecaster.features import BASE_FEATURES, FEATURE_SETS, MARGIN_FEATURES, add_margins
from soil_moisture_forecaster.metrics import cluster_bootstrap_improvement, summary
from soil_moisture_forecaster.models import GRIDS, Persistence

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT.parent / "02_software" / "backend"
REAL_MODEL = ROOT / "models" / "soil_moisture_forecaster" / "1.0.0"


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    """A small prepared dataset made by the real generator and preparation pipeline."""
    base = tmp_path_factory.mktemp("ds")
    run = lambda *a: subprocess.run([sys.executable, "-m", *a], cwd=BACKEND, capture_output=True, text=True, check=True)
    run("ai_dataset_simulator", "--out", str(base), "--run-name", "raw", "--raw-only", "--noise-model", "measurement",
        "--experiments-per-scenario", "8", "--duration-min", "300", "--seed", "5")
    run("ai_dataset_simulator.prepare", "--raw-run", str(base / "raw"), "--name", "prepared")
    return base / "prepared"


@pytest.fixture()
def small_grids(monkeypatch):
    tiny = {"ridge": [{"alpha": 1.0}], "random_forest": [{"n_estimators": 10, "min_samples_leaf": 20, "max_features": 1.0, "max_depth": None}],
            "gradient_boosting": [{"learning_rate": 0.1, "max_leaf_nodes": 15, "min_samples_leaf": 20, "max_iter": 30}],
            "gradient_boosting_classic": [{"n_estimators": 10, "max_depth": 3, "learning_rate": 0.2, "subsample": 0.7}]}
    for k, v in tiny.items():
        monkeypatch.setitem(GRIDS, k, v)


# ------------------------------------------------------------------ rule 8: the test split stays out of selection
def test_only_the_final_evaluation_ever_loads_the_test_split():
    for path in (ROOT / "src" / "soil_moisture_forecaster").glob("*.py"):
        loads = [n for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.Call)
                 and getattr(n.func, "id", getattr(n.func, "attr", "")) == "load_split"]
        uses_test = any(isinstance(a, ast.Constant) and a.value == "test" for n in loads for a in n.args)
        assert uses_test == (path.name == "evaluate_final.py"), path.name


# ------------------------------------------------------------------ features, metrics, data
def test_margin_features_follow_their_definition():
    df = add_margins(pd.DataFrame({"soil_moisture_pct": [40.0], "moisture_start_pct": [30.0], "moisture_stop_pct": [70.0]}))
    assert df["moisture_margin_to_start_pct"][0] == 10.0 and df["moisture_margin_to_stop_pct"][0] == 30.0
    assert FEATURE_SETS["B_threshold_margins"] == BASE_FEATURES + MARGIN_FEATURES and len(BASE_FEATURES) == 11


def test_bootstrap_interval_is_above_zero_only_for_a_real_improvement():
    rng = np.random.default_rng(0)
    groups = np.repeat(np.arange(40), 25)
    truth_err = rng.normal(0, 1, 1000)
    better = cluster_bootstrap_improvement(truth_err * 0.3, truth_err, groups)
    same = cluster_bootstrap_improvement(truth_err, truth_err, groups)
    assert better["ci95"][0] > 0.5 and same["ci95"] == [0.0, 0.0]
    noisy_pair = cluster_bootstrap_improvement(rng.normal(0, 1, 1000), rng.normal(0, 1, 1000), groups)
    assert noisy_pair["ci95"][0] < 0 < noisy_pair["ci95"][1]


def test_summary_metrics_and_bias_sign():
    s = summary(np.array([10.0, 20.0]), np.array([12.0, 21.0]))
    assert s["mae"] == 1.5 and s["bias"] == 1.5 and round(s["rmse"], 4) == round(((4 + 1) / 2) ** 0.5, 4)
    assert summary(np.array([10.0]), np.array([8.0]))["bias"] < 0


def test_dataset_integrity_is_verified_and_strided_rows_are_regular(dataset, tmp_path):
    verify(dataset)
    copy_dir = tmp_path / "copy"
    copy_dir.mkdir()
    for p in dataset.iterdir():
        (copy_dir / p.name).write_bytes(p.read_bytes())
    with (copy_dir / "train.csv").open("a") as fh:
        fh.write("x\n")
    with pytest.raises(DatasetError, match="checksum"):
        verify(copy_dir)
    tr = load_split(dataset, "train")
    assert set(strided(tr, 10)["raw_seq"] % 10) == {0} and "moisture_margin_to_start_pct" in tr


def test_persistence_predicts_no_change():
    assert Persistence().fit(None, None).predict(np.zeros((3, 2))).tolist() == [0.0, 0.0, 0.0]


# ------------------------------------------------------------------ the pre-registered selection rule
def fake_eval(algo, fset, maes, ci_low=0.2):
    return {"algorithm": algo, "feature_set": fset, "params": {},
            "horizons": {str(h): {"mae_mean": m, "mae_std_over_seeds": 0.0,
                                  "vs_persistence": {"relative_improvement": 0.3, "ci95": [ci_low, 0.4]}}
                         for h, m in zip(HORIZONS_MIN, maes)}}


def run_selection(monkeypatch, tmp_path, dataset, evals):
    monkeypatch.setattr(compare, "REPORT_DIR", tmp_path)
    for i, e in enumerate(evals):
        (tmp_path / f"evaluation_{i}.json").write_text(json.dumps(e))
    return compare.select(dataset)


def test_selection_prefers_the_simpler_model_when_results_are_within_one_percent(monkeypatch, tmp_path, dataset):
    r = run_selection(monkeypatch, tmp_path, dataset, [fake_eval("random_forest", "B_threshold_margins", [3.0, 3.0, 3.0]),
                                                      fake_eval("ridge", "B_threshold_margins", [3.02, 3.02, 3.02]),
                                                      fake_eval("gradient_boosting", "B_threshold_margins", [3.05, 3.05, 3.05])])
    assert r["chosen"]["algorithm"] == "ridge" and len(r["equivalent_within_margin"]) == 2


def test_selection_takes_the_best_when_the_gap_is_larger_than_the_margin(monkeypatch, tmp_path, dataset):
    r = run_selection(monkeypatch, tmp_path, dataset, [fake_eval("random_forest", "B_threshold_margins", [3.0, 3.0, 3.0]),
                                                      fake_eval("ridge", "B_threshold_margins", [3.2, 3.2, 3.2])])
    assert r["chosen"]["algorithm"] == "random_forest"


def test_a_model_that_does_not_reliably_beat_persistence_is_never_chosen(monkeypatch, tmp_path, dataset):
    r = run_selection(monkeypatch, tmp_path, dataset, [fake_eval("random_forest", "B_threshold_margins", [1.0, 1.0, 1.0], ci_low=-0.01),
                                                      fake_eval("ridge", "A_base", [5.0, 5.0, 5.0])])
    assert r["chosen"]["algorithm"] == "ridge"
    monkeypatch.setattr(compare, "REPORT_DIR", tmp_path / "none")
    (tmp_path / "none").mkdir()
    (tmp_path / "none" / "evaluation_x.json").write_text(json.dumps(fake_eval("ridge", "A_base", [5, 5, 5], ci_low=-0.1)))
    with pytest.raises(SystemExit, match="persistence"):
        compare.select(dataset)


# ------------------------------------------------------------------ end to end on the small dataset
@pytest.fixture(scope="module")
def trained(dataset, tmp_path_factory):
    mp = pytest.MonkeyPatch()
    tiny = {"ridge": [{"alpha": 1.0}], "random_forest": [{"n_estimators": 12, "min_samples_leaf": 20, "max_features": 1.0, "max_depth": None}],
            "gradient_boosting": [{"learning_rate": 0.1, "max_leaf_nodes": 15, "min_samples_leaf": 20, "max_iter": 30}]}
    for k, v in tiny.items():
        mp.setitem(GRIDS, k, v)
    reports = tmp_path_factory.mktemp("reports")
    mp.setattr(compare, "REPORT_DIR", reports)
    for algo in ("ridge", "random_forest", "gradient_boosting"):
        for fset in FEATURE_SETS:
            compare.tune(dataset, algo, fset)
            compare.evaluate(dataset, algo, fset, (0,))
    compare.select(dataset)
    root = tmp_path_factory.mktemp("models")
    out = train_mod.train(dataset, "9.9.9", models_root=root)
    yield out, dataset, root, reports
    mp.undo()


def test_comparison_writes_a_complete_selection(trained):
    _, _, _, reports = trained
    sel = json.loads((reports / "selection.json").read_text())
    assert len(sel["candidates"]) == 6 and sel["rule"]["test_split"].startswith("not used")
    assert sel["chosen"]["feature_set"] in FEATURE_SETS


def test_the_artifact_folder_is_complete_and_reproducible(trained):
    out, dataset, root, _ = trained
    assert {p.name for p in out.iterdir()} == {"forecaster.joblib", "feature_contract.json", "training_config.json", "dataset_reference.json",
                                               "selection.json", "environment.json", "requirements.lock.txt"}
    contract = verify_artifact(out)
    assert contract["model_sha256"] == sha256(out / "forecaster.joblib") and contract["dataset_version"] == "prepared"
    assert [f["name"] for f in contract["features"]] == joblib.load(out / "forecaster.joblib")["feature_names"]
    ref = json.loads((out / "dataset_reference.json").read_text())
    assert ref["prepared_checksums_sha256"]["train.csv"] == sha256(dataset / "train.csv")
    again = train_mod.train(dataset, "9.9.10", models_root=root)
    a, b = joblib.load(out / "forecaster.joblib"), joblib.load(again / "forecaster.joblib")
    X = load_split(dataset, "validation")[a["feature_names"]].head(500)
    for h in HORIZONS_MIN:
        assert np.array_equal(a["models"][h].predict(X), b["models"][h].predict(X))


def test_a_version_is_never_overwritten(trained):
    out, dataset, root, _ = trained
    with pytest.raises(SystemExit, match="never overwritten"):
        train_mod.train(dataset, out.name, models_root=root)


def base_inputs(**over):
    row = {"soil_moisture_pct": 45.0, "soil_temperature_c": 22.0, "pump_state": 0, "moisture_change_5m": -0.4, "moisture_change_15m": -1.2,
           "moisture_rate_5m_pct_per_min": -0.08, "moisture_rate_15m_pct_per_min": -0.08, "minutes_since_last_watering": 40.0,
           "no_watering_in_history": 0, "pump_state_duration_min": 40.0, "pump_state_duration_censored": 0,
           "moisture_start_pct": 30.0, "moisture_stop_pct": 60.0}
    row.update(over)
    return row


def test_forecaster_matches_the_vectorised_model_output(trained):
    out, dataset, _, _ = trained
    fc = Forecaster.load(out)
    bundle = joblib.load(out / "forecaster.joblib")
    val = load_split(dataset, "validation").head(40)
    for _, r in val.iterrows():
        inputs = {k: r[k] for k in BASE_FEATURES + ["moisture_start_pct", "moisture_stop_pct"]}
        for h in HORIZONS_MIN:
            expected = min(100.0, max(0.0, r["soil_moisture_pct"] + bundle["models"][h].predict(r[fc.features].to_frame().T.astype(float))[0]))
            assert fc.predict(inputs, h).moisture_pct == pytest.approx(expected, abs=1e-3)


@pytest.mark.parametrize("bad", [{"soil_moisture_pct": None}, {"soil_moisture_pct": float("nan")}, {"soil_temperature_c": float("inf")},
                                 {"soil_moisture_pct": 120.0}, {"moisture_stop_pct": 30.0}, {"moisture_stop_pct": 20.0},
                                 {"pump_state": "on"}])
def test_unusable_inputs_raise_instead_of_producing_a_forecast(trained, bad):
    fc = Forecaster.load(trained[0])
    with pytest.raises(InputError):
        fc.predict(base_inputs(**bad), 30)


def test_missing_inputs_and_unknown_horizons_are_rejected(trained):
    fc = Forecaster.load(trained[0])
    for key in ("moisture_start_pct", "moisture_stop_pct", "soil_temperature_c", "moisture_rate_5m_pct_per_min"):
        inputs = base_inputs()
        del inputs[key]
        with pytest.raises(InputError):
            fc.predict(inputs, 30)
    for h in (0, 10, 45, 120):
        with pytest.raises(InputError):
            fc.predict(base_inputs(), h)


def test_forecast_is_clipped_and_out_of_range_inputs_are_flagged(trained):
    fc = Forecaster.load(trained[0])
    f = fc.predict(base_inputs(), 60)
    assert 0 <= f.moisture_pct <= 100 and f.model_version.endswith("9.9.9") and f.horizon_min == 60
    odd = fc.predict(base_inputs(soil_temperature_c=79.0, minutes_since_last_watering=99999.0), 30)
    assert any("soil_temperature_c" in w or "minutes_since_last_watering" in w for w in odd.warnings)


def test_a_tampered_model_or_the_wrong_sklearn_version_is_refused(trained, tmp_path):
    out = trained[0]
    copy_dir = tmp_path / "tampered"
    copy_dir.mkdir()
    for p in out.iterdir():
        (copy_dir / p.name).write_bytes(p.read_bytes())
    with (copy_dir / "forecaster.joblib").open("ab") as fh:
        fh.write(b"x")
    with pytest.raises(ArtifactError, match="SHA-256"):
        Forecaster.load(copy_dir)
    other = tmp_path / "otherversion"
    other.mkdir()
    for p in out.iterdir():
        (other / p.name).write_bytes(p.read_bytes())
    contract = json.loads((other / "feature_contract.json").read_text())
    contract["training_environment"]["scikit_learn"] = "0.24.2"
    (other / "feature_contract.json").write_text(json.dumps(contract))
    with pytest.raises(ArtifactError, match="scikit-learn"):
        Forecaster.load(other)
    assert Forecaster.load(other, strict_sklearn=False)


def test_the_test_split_can_be_evaluated_only_once_per_model_version(trained):
    out, dataset, _, _ = trained
    report = evaluate_final.evaluate(dataset, out)
    assert set(report["criteria"]) == set(report["acceptance_checks"]) and set(report["horizons"]) == {"15", "30", "60"}
    assert report["horizons"]["30"]["improvement_vs_persistence"]["ci95"][0] > -1
    assert (out / "evaluation_report.json").is_file()
    with pytest.raises(SystemExit, match="already used"):
        evaluate_final.evaluate(dataset, out)


# ------------------------------------------------------------------ the shipped artifact
@pytest.mark.skipif(not REAL_MODEL.exists(), reason="shipped model artifact not present")
def test_shipped_artifact_is_intact_and_beats_persistence_in_its_report():
    contract = verify_artifact(REAL_MODEL)
    assert contract["model_version"] == "soil_moisture_forecaster-1.0.0" and contract["horizons_min"] == [15, 30, 60]
    report = json.loads((REAL_MODEL / "evaluation_report.json").read_text())
    assert report["verdict"].startswith("ACCEPTED") and all(report["acceptance_checks"].values())
    fc = Forecaster.load(REAL_MODEL)
    dry = fc.predict(base_inputs(), 30).moisture_pct
    assert 0 <= dry <= 45
