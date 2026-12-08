"""Stage 08 policy evaluation: how good are the proactive WATERING_REQUIRED_SOON alerts on the independent holdout?

Per sample: an alert is issued iff the engine's rules say so (probability within the SOON horizon >= policy value AND reliable range).
Per episode (one real start-threshold reaching): lead time = minutes between the FIRST alert of that episode and the actual event.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from irrigation_ai import CAP_MIN
from irrigation_ai.recommendation import EngineConfig
from irrigation_ai.runtime import TimeToStartModel


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--root", default="."); a = ap.parse_args(argv)
    root = Path(a.root).resolve(); cfg = EngineConfig()
    m = TimeToStartModel.load(root / "models" / "time_to_start" / "1.0.0")
    parts = [pd.read_pickle(root / "data" / "datasets" / "v2" / f"{n}.pkl.gz") for n in ("holdout_closed", "holdout_noirr")]
    df = pd.concat(parts, ignore_index=True)
    e = df[(df.t1_eligible == 1) & df.tt_min.notna()].reset_index(drop=True)
    r = m.predict_batch(e)
    width_ok = (r["p90"] - r["p10"]) <= np.maximum(cfg.max_interval_width_min, cfg.max_interval_width_ratio * r["p50"])
    in_range = np.ones(len(e), dtype=bool)
    for k, (lo, hi) in m.contract["training_ranges"].items():
        if k in e.columns:
            in_range &= ((e[k] >= lo) & (e[k] <= hi)).to_numpy()
    reliable = width_ok & in_range
    alert = reliable & (r[f"prob_{cfg.soon_horizon_min}"] >= cfg.soon_probability)
    tt = e.tt_min.to_numpy()
    out = {"policy": {"soon_horizon_min": cfg.soon_horizon_min, "soon_probability": cfg.soon_probability,
                      "max_interval_width_min": cfg.max_interval_width_min, "max_interval_width_ratio": cfg.max_interval_width_ratio},
           "samples": int(len(e)), "share_reliable": round(float(reliable.mean()), 4), "share_alerting": round(float(alert.mean()), 4)}
    need30 = tt <= 30
    out["sample_level"] = {"alert_recall_when_threshold_within_30min": round(float(alert[need30].mean()), 4),
                           "alert_precision_threshold_within_60min": round(float((tt[alert] <= 60).mean()), 4),
                           "alert_precision_threshold_within_30min": round(float((tt[alert] <= 30).mean()), 4),
                           "false_alarm_share_threshold_not_within_90min": round(float((tt[alert] > 90).mean()), 4)}
    ev = e.assign(alert=alert, event_ts=e.timestamp + e.tt_min * 60.0, reached=e.tt_event == 1)
    ep = ev[ev.reached].groupby(["experiment_id", "event_ts"])
    first_alert = ev[ev.reached & ev.alert].groupby(["experiment_id", "event_ts"]).timestamp.min()
    leads = []
    for key, _ in ep:
        fa = first_alert.get(key)
        leads.append(np.nan if fa is None else (key[1] - fa) / 60.0)
    leads = np.array(leads, dtype=float)
    out["episode_level"] = {"episodes": int(len(leads)), "episodes_with_any_alert": round(float(np.mean(~np.isnan(leads))), 4),
                            "episodes_with_lead_time_at_least_10min": round(float(np.mean(np.nan_to_num(leads, nan=0) >= 10)), 4),
                            "median_lead_time_min_when_alerted": round(float(np.nanmedian(leads)), 2)}
    path = root / "reports" / "stage08" / "policy_evaluation.json"; path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1) + "\n"); print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
