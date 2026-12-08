"""Render reports/stage07/evaluation_stage07.json as EVALUATION_STAGE07.md (English)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def _row(cells) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def render(r: dict, robustness_before: dict | None = None) -> str:
    L = [f"# Stage 07 evaluation: {r['model_version']}", "",
         f"Independent holdout `{r['holdout']}`: {r['samples']:,} samples from {r['experiments']} experiments generated from a different master seed "
         "(no experiment seed overlaps the training data; the model was frozen, nothing was tuned). The stage 05 test split is not used here (plan rule 8).", "",
         f"**Verdict: {r['verdict']}**", "", "## Acceptance criteria (fixed in code before the holdout was evaluated)", "",
         "| Criterion | Rule | Result |", "|---|---|---|"]
    for k, rule in r["criteria"].items():
        L.append(_row([k, rule, "pass" if r["acceptance_checks"][k] else "**FAIL**"]))
    L += ["", "## Overall (holdout)", "", "| Horizon | Model MAE | Persistence MAE | Improvement (95 % interval) | RMSE | Bias | Stage 06 test MAE |", "|---:|---:|---:|---|---:|---:|---:|"]
    for h, e in r["horizons"].items():
        i = e["improvement_vs_persistence"]
        L.append(_row([f"{h} min", e["model"]["mae"], e["persistence"]["mae"], f"{i['relative_improvement']:.1%} ({i['ci95'][0]:.1%} to {i['ci95'][1]:.1%})",
                       e["model"]["rmse"], e["model"]["bias"], e["stage06_test_mae"]]))
    for h in ("30",):
        L += ["", f"## Strata at the {h}-minute horizon (MAE; improvement over persistence; bias)", ""]
        for kind, rows in r["horizons"][h]["strata"].items():
            L += [f"**{kind}**", "", "| Stratum | Samples | Model MAE | Persistence MAE | Improvement | Bias |", "|---|---:|---:|---:|---:|---:|"]
            for name, d in rows.items():
                L.append(_row([name, d["model"]["n"], d["model"]["mae"], d["persistence"]["mae"], f"{d['relative_improvement']:.1%}", d["model"]["bias"]]))
            L.append("")
    L += ["## Threshold Timing Error", "",
          "Predicted crossing = first instant the piecewise-linear path (now, +15, +30, +60 min) reaches the threshold. Actual crossing = first observed reading at or beyond it within 60 minutes. "
          "Baseline = the current 5-minute rate of change continued.", ""]
    for kind, t in r["threshold_timing"].items():
        L += [f"**{kind} threshold** ({t['population']})", "", "| | Samples | Actual crossings | Precision | Recall | F1 | Median abs timing error (min) | Within 5 min | Within 10 min |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for name in ("model", "linear_trend_baseline"):
            m = t[name]
            L.append(_row([name, m["samples"], m["actual_crossings"], m["precision"], m["recall"], m["f1"], m.get("timing_median_abs_min", "n/a"),
                           m.get("within_5_min", "n/a"), m.get("within_10_min", "n/a")]))
        L.append("")
    rob = r["input_robustness"]
    L += ["## Input robustness (artifact loader)", "",
          f"{rob['refused_correctly']} of {rob['invalid_cases']} invalid inputs refused with `InputError`; {rob['valid_edge_ok']} of {rob['valid_edge_cases']} valid boundary inputs produced a forecast in 0-100."]
    if robustness_before:
        L.append(f" Before the stage 07 hardening of `artifact.py` the loader refused {robustness_before['refused_correctly']} of {robustness_before['invalid_cases']} "
                 f"and wrongly produced forecasts for: " + "; ".join(robustness_before["accepted_wrongly"]) + ".")
    L += ["", "## Temperature sensitivity (informational counterfactual, 30 min)", "",
          "Mean change of the forecast when only the soil temperature is shifted: " + ", ".join(f"{k}: {v:+.4f}" for k, v in r["temperature_sensitivity"]["30"]["mean_forecast_change_points"].items())
          + " moisture points. The model is almost insensitive to temperature although the simulator makes drying faster above 25 C "
          "(evaporation factor 1 + (T - 25) / 50). The recent rate-of-change features already carry that effect, and the temperature strata show no degradation "
          "(see the soil_temperature_c table). Temperature also drifts inside each experiment (a daily-like cycle of a few degrees, mean range about 6 C), so ordinary temperature change is covered; large abrupt jumps are not.", "",
          f"Batch predictions equal `Forecaster.predict` (max difference {r['batch_vs_loader_max_abs_difference']} points).", "",
          "## Not covered", "", "- Real sensor data (plan 9.2, rule 9). Everything above is simulator data.", f"- Created: {r['created_at_utc']}", ""]
    return "\n".join(L)


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--report", default="reports/stage07/evaluation_stage07.json")
    p.add_argument("--robustness-before", default=None)
    a = p.parse_args(argv)
    r = json.loads(Path(a.report).read_text())
    before = json.loads(Path(a.robustness_before).read_text()) if a.robustness_before else None
    out = Path(a.report).with_name("EVALUATION_STAGE07.md")
    out.write_text(render(r, before))
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
