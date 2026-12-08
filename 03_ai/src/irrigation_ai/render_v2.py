"""Render reports/stage07b/evaluation_v2.json and reports/stage08/policy_evaluation.json as markdown (English)."""

from __future__ import annotations

import json
from pathlib import Path


def _t(head, rows):
    return ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"] + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]


def render(r: dict, policy: dict | None) -> str:
    L = ["# Stage 07b evaluation: plan change 001 models", "",
         f"Models: time-to-start {r['time_to_start_model']}, no-irrigation moisture forecast {r['moisture_model']}. **Simulator data only (prototype); nothing here is field-validated.**", "",
         f"Independent holdout: {r['holdout']['closed_loop_experiments']} closed-loop experiments (seed 77070) and {r['holdout']['no_irrigation_experiments']} no-irrigation experiments (seed 77071), "
         f"{r['holdout']['readings']:,} readings. No holdout seed appears in training or calibration data.", "", f"**Verdict: {r['verdict']}**", "",
         "## Acceptance criteria (written before the holdout numbers were seen)", ""]
    L += _t(["Criterion", "Rule", "Result"], [(k, v, "pass" if r["acceptance_checks"][k] else "**FAIL**") for k, v in r["criteria"].items()])
    p, t = r["task1_population"], r["task1_time_to_start"]
    L += ["", "## Task 1: time to the start threshold", "",
          f"Eligible samples (pump OFF, moisture above the start threshold): {p['eligible_samples']:,}; dropped as censored-unknown: {p['dropped_as_censored_unknown']:,}; at the {240}-minute cap: {p['share_at_cap']:.1%}.", ""]
    L += _t(["Measure", "Model (P50)", "Best trend baseline", "n"],
            [("MAE, all", t["p50_mae"], t["baseline_mae"][t["best_baseline"]], p["eligible_samples"])] +
            [(f"MAE, true time {k[len('p50_mae_true_'):].replace('_', '-')} min", v["model"], v["baseline"], v["n"]) for k, v in t.items() if k.startswith("p50_mae_true_")])
    i = t["improvement_vs_best_baseline"]
    L += ["", f"Best baseline: `{t['best_baseline']}` (all baselines: {t['baseline_mae']}). Improvement over it: {i['relative_improvement']:.1%} (95 % interval {i['ci95'][0]:.1%} to {i['ci95'][1]:.1%}). "
          f"The trend baselines are simple and weak right after watering, so this percentage overstates the gain against a careful engineer's baseline; the absolute errors are the honest figures.",
          f"P10-P90 coverage: {t['p10_p90_coverage']:.1%} (nominal 80 %); mean width {t['mean_interval_width_min']} min; median absolute error of P50: {t['p50_median_abs_error']} min.", ""]
    for kind, rows in t["strata"].items():
        L += [f"**{kind}**", ""] + _t(["Stratum", "n", "P50 MAE", "Baseline MAE", "P10-P90 coverage"], [(k, v["n"], v["p50_mae"], v["baseline_mae"], f"{v['coverage']:.1%}") for k, v in rows.items()]) + [""]
    L += ["## Task 3: watering-need probabilities (derived from the time distribution, calibrated)", ""]
    L += _t(["Horizon", "Base rate", "Brier", "ECE", "Best trend baseline Brier", "Direct classifier Brier", "Direct classifier ECE"],
            [(f"{h} min", e["base_rate"], e["brier"], e["ece"], e["best_baseline_brier"], e.get("direct_classifier_brier", "n/a"), e.get("direct_classifier_ece", "n/a")) for h, e in r["task3_watering_need_probability"].items()])
    for h, e in r["task3_watering_need_probability"].items():
        L += ["", f"Reliability, {h} minutes:", ""] + _t(["Bin", "n", "Mean predicted", "Observed"], [(b["bin"], b["n"], b["mean_predicted"], b["observed"]) for b in e["reliability"]])
    L += ["", "## Task 2: moisture forecast with the pump staying OFF", ""]
    for scope in ("no_irrigation_runs", "closed_loop_windows_without_pump_start"):
        L += [f"**{scope.replace('_', ' ')}**", ""]
        rows = []
        for h, e in r["task2_moisture_no_irrigation"].items():
            s = e[scope]
            rows.append((f"{h} min", s["model"]["n"], s["model"]["mae"], s["persistence"]["mae"], s["linear_trend"]["mae"], s["model"]["bias"],
                         f"{s['improvement_vs_persistence']['relative_improvement']:.1%} ({s['improvement_vs_persistence']['ci95'][0]:.1%} to {s['improvement_vs_persistence']['ci95'][1]:.1%})"))
        L += _t(["Horizon", "n", "Model MAE", "Persistence MAE", "Linear-trend MAE", "Model bias", "Improvement vs persistence"], rows) + [""]
    L += ["In the pure no-irrigation runs the drying is close to deterministic in the simulator, so a linear trend is already strong; the model's larger advantage is in the closed-loop windows, where the trend must cope with recent watering. Real soils will be less regular.", "",
          "## Input robustness", "", f"{r['input_robustness']['invalid_cases_run']} invalid inputs run on both models; wrongly accepted: {r['input_robustness']['wrongly_accepted'] or 'none'}; inapplicable states (pump running, threshold already reached) return NOT_APPLICABLE without a number: {r['input_robustness']['not_applicable_cases_ok']}.", ""]
    if policy:
        s, e = policy["sample_level"], policy["episode_level"]
        L += ["## Stage 08 alert policy (WATERING_REQUIRED_SOON) on the same holdout", "",
              f"Policy: alert when P(start threshold within {policy['policy']['soon_horizon_min']} min) >= {policy['policy']['soon_probability']} and the prediction is reliable (range width at most max({policy['policy']['max_interval_width_min']} min, {policy['policy']['max_interval_width_ratio']} x P50), inputs inside the training range). These values are policy defaults, not tuned on the holdout.", ""]
        L += _t(["Measure", "Value"], [("share of samples judged reliable", policy["share_reliable"]), ("share of samples that alert", policy["share_alerting"]),
                                       ("alert recall when the threshold is reached within 30 min", s["alert_recall_when_threshold_within_30min"]),
                                       ("alert precision, threshold reached within 60 min", s["alert_precision_threshold_within_60min"]),
                                       ("alert precision, threshold reached within 30 min", s["alert_precision_threshold_within_30min"]),
                                       ("alerts where the threshold is not reached within 90 min", s["false_alarm_share_threshold_not_within_90min"]),
                                       ("real threshold events (episodes)", e["episodes"]), ("episodes with any earlier alert", e["episodes_with_any_alert"]),
                                       ("episodes with at least 10 min notice", e["episodes_with_lead_time_at_least_10min"]), ("median notice (min)", e["median_lead_time_min_when_alerted"])])
    L += ["", f"Created: {r['created_at_utc']}", ""]
    return "\n".join(L)


def main() -> int:
    root = Path(".")
    r = json.loads((root / "reports/stage07b/evaluation_v2.json").read_text())
    pol_path = root / "reports/stage08/policy_evaluation.json"
    out = root / "reports/stage07b/EVALUATION_V2.md"
    out.write_text(render(r, json.loads(pol_path.read_text()) if pol_path.exists() else None))
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
