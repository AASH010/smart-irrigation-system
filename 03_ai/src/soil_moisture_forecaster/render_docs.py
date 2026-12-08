"""Writes EVALUATION_REPORT.md and model_card.md of a model folder from its JSON files (numbers are never typed by hand)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _pct(x: float) -> str:
    return f"{x:.1%}"


def render(model_dir: Path) -> None:
    contract = json.loads((model_dir / "feature_contract.json").read_text())
    cfg = json.loads((model_dir / "training_config.json").read_text())
    ref = json.loads((model_dir / "dataset_reference.json").read_text())
    rep = json.loads((model_dir / "evaluation_report.json").read_text())
    sel = json.loads((model_dir / "selection.json").read_text())
    env = json.loads((model_dir / "environment.json").read_text())
    name = contract["model_version"]

    lines = [f"# Evaluation report: {name}", "",
             f"Test split of dataset `{rep['dataset_version']}`: {rep['test_samples']:,} samples from {rep['test_experiments']} experiments the model never saw. "
             "The test split was used once, after the model was chosen on validation data.", "",
             f"**Verdict: {rep['verdict']}**", "", "## Acceptance criteria (fixed before the test run)", "",
             "| Criterion | Rule | Result |", "|---|---|---|"]
    for k, rule in rep["criteria"].items():
        lines.append(f"| {k} | {rule} | {'pass' if rep['acceptance_checks'][k] else 'FAIL'} |")
    lines += ["", "## Overall results", "",
              "| Horizon | Model MAE | Persistence MAE | Improvement (95 % interval) | Model RMSE | Persistence RMSE | Bias | Validation MAE |",
              "|---:|---:|---:|---|---:|---:|---:|---:|"]
    for h, e in rep["horizons"].items():
        i = e["improvement_vs_persistence"]
        lines.append(f"| {h} min | {e['model']['mae']} | {e['persistence']['mae']} | {_pct(i['relative_improvement'])} ({_pct(i['ci95'][0])} to {_pct(i['ci95'][1])}) "
                     f"| {e['model']['rmse']} | {e['persistence']['rmse']} | {e['model']['bias']} | {e['validation_mae']} |")
    lines += ["", "Bias = mean(prediction - actual) in moisture percentage points; negative means the model under-forecasts moisture. "
              "Intervals come from resampling whole experiments.", ""]
    for kind, title in (("scenario", "By scenario"), ("moisture_band", "By current moisture band (%)"), ("pump_state", "By pump state (0 = off, 1 = on)")):
        lines += [f"## {title}", "", "| Segment | Samples | MAE 15 min | MAE 30 min | MAE 60 min | Persistence MAE 30 min |", "|---|---:|---:|---:|---:|---:|"]
        for seg in rep["horizons"]["30"]["segments"][kind]:
            row = {h: rep["horizons"][h]["segments"][kind][seg] for h in rep["horizons"]}
            lines.append(f"| {seg} | {row['30']['model']['n']:,} | {row['15']['model']['mae']} | {row['30']['model']['mae']} | {row['60']['model']['mae']} | {row['30']['persistence']['mae']} |")
        lines.append("")
    lines += ["## Not covered by this report", "", *[f"- {x}" for x in rep["not_covered_yet"]], ""]
    (model_dir / "EVALUATION_REPORT.md").write_text("\n".join(lines))

    seg = rep["horizons"]["30"]["segments"]["pump_state"]
    card = [f"# Model card: {name}", "",
            "## What it does",
            "Forecasts soil moisture 15, 30 or 60 minutes ahead (the `ai_forecast_horizon_minutes` setting) from the latest readings, the recent trend, "
            "the pump state and the active plant profile's start and stop thresholds. It only forecasts. Recommendations are made by a separate layer and "
            "only the rule-based controller can act (plan rule 10).", "",
            "## Model",
            f"- Algorithm: {cfg['algorithm'].replace('_', ' ')} (one model per horizon, predicting the change in moisture), feature set `{cfg['feature_set']}` ({len(contract['features'])} inputs).",
            f"- Chosen on validation data by a rule fixed beforehand (best mean validation MAE; within 1 % the simplest wins). Runner-up: gradient boosting.",
            f"- Trained on the train split only, {cfg['train_rows_used']:,} of {cfg['train_rows_available']:,} rows (every {cfg['train_row_stride']}th minute of each experiment).",
            f"- Library versions: scikit-learn {env['scikit_learn']}, numpy {env['numpy']}, pandas {env['pandas']}, joblib {env['joblib']} (see `requirements.lock.txt`). The artifact is refused under a different scikit-learn major.minor version.",
            f"- File: `{contract['model_file']}`, SHA-256 `{contract['model_sha256']}`.", "",
            "## Data",
            f"Dataset `{ref['dataset_version']}`: {ref['counts']['experiments']} simulated experiments; train / validation / test samples "
            f"{ref['counts']['train_samples']:,} / {ref['counts']['validation_samples']:,} / {ref['counts']['test_samples']:,}. "
            "Whole experiments never cross splits. Simulator data only.", "",
            "## Performance (test split)"]
    for h, e in rep["horizons"].items():
        card.append(f"- {h} min: MAE {e['model']['mae']} vs {e['persistence']['mae']} for persistence ({_pct(e['improvement_vs_persistence']['relative_improvement'])} better).")
    card += ["", "## Known weaknesses",
             f"- **While the pump is on** the forecast is much less accurate: at 30 min MAE {seg['1']['model']['mae']} vs {seg['0']['model']['mae']} while off, and only "
             f"{_pct(1 - seg['1']['model']['mae'] / seg['1']['persistence']['mae'])} better than persistence. How fast soil wets depends on the emitter and soil, which the model cannot see until watering has run for a while.",
             "- Very wet soil (85 % and above) is rare in the data; the test sample there is small, so its error figures are uncertain.",
             "- It relies on the profile thresholds because the pump is switched around them; it will mis-forecast if the real controller follows a different rule.",
             "- Trained on simulator data with simulated sensor noise. Real sensor noise, soil physics and emitters are unvalidated.", "",
             "## Intended use and limits",
             "Use the forecast as an input to threshold-timing and recommendations, with the rule-based controller keeping all protections. "
             "Do not treat simulator success as evidence of agronomic benefit; validate on documented real sensor data before relying on it. "
             "Inputs must be complete: with a missing or invalid input the system must show no forecast, not a guess.", ""]
    (model_dir / "model_card.md").write_text("\n".join(card))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", required=True)
    render(Path(ap.parse_args().model_dir))
    sys.exit(0)
