"""One-command dataset generation.

    python -m ai_dataset_simulator --out ./ai_dataset_output
    python -m ai_dataset_simulator --out D:\\data --run-name pilot-01 --seed 7 --experiments-per-scenario 12
    python -m ai_dataset_simulator --config my_run.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from ai_dataset_simulator.matrix import ConfigError, DatasetConfig, TRAINING_SCENARIOS
from ai_dataset_simulator.writer import DatasetError, build_dataset


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ai_dataset_simulator", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", help="base output directory (env AI_DATASET_OUTPUT_DIR, default ./ai_dataset_output)")
    p.add_argument("--run-name", help="run folder name; default ds-seed<SEED>-<UTC time>. Existing runs are never overwritten")
    p.add_argument("--config", help="JSON file with DatasetConfig fields; command-line flags override it")
    p.add_argument("--seed", type=int)
    p.add_argument("--experiments-per-scenario", type=int)
    p.add_argument("--scenarios", nargs="+", help=f"subset of: {', '.join(TRAINING_SCENARIOS)}")
    p.add_argument("--duration-min", type=int)
    p.add_argument("--interval-s", type=int, help="simulated telemetry publishing interval")
    p.add_argument("--jitter-s", type=int)
    p.add_argument("--noise-model", choices=("state", "measurement"),
                   help="state: noise perturbs the soil (main simulator); measurement: noise is on the sensor reading")
    p.add_argument("--horizons", type=int, nargs="+", help="forecast horizons in minutes")
    p.add_argument("--primary-horizon", type=int)
    p.add_argument("--test-fraction", type=float)
    p.add_argument("--raw-only", action="store_true",
                   help="write only the raw layer (raw telemetry, experiments, profiles, manifest); "
                        "final train/validation/test files come from `python -m ai_dataset_simulator.prepare`")
    p.add_argument("--plan-only", action="store_true",
                   help="do not simulate; print the experiment-matrix fingerprint and per-scenario counts")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        data: dict = {}
        if args.config:
            data.update(json.loads(Path(args.config).read_text(encoding="utf-8")))
        overrides = {
            "seed": args.seed, "experiments_per_scenario": args.experiments_per_scenario,
            "scenarios": args.scenarios, "duration_min": args.duration_min,
            "telemetry_interval_s": args.interval_s, "interval_jitter_s": args.jitter_s, "noise_model": args.noise_model,
            "horizons_min": args.horizons, "primary_horizon_min": args.primary_horizon,
            "test_fraction": args.test_fraction,
        }
        data.update({k: v for k, v in overrides.items() if v is not None})
        cfg = DatasetConfig.from_dict(data)
        if args.plan_only:
            from collections import Counter
            from ai_dataset_simulator.matrix import matrix_checksum, plan_experiments
            specs = plan_experiments(cfg)
            print(f"matrix_checksum={matrix_checksum(specs)}")
            print("experiments per scenario:", dict(Counter(sp.scenario for sp in specs)), "total", len(specs))
            return 0
        out = args.out or os.environ.get("AI_DATASET_OUTPUT_DIR") or "ai_dataset_output"
        run_name = args.run_name or f"ds-seed{cfg.seed}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}"
        path = build_dataset(cfg, out, run_name, with_samples=not args.raw_only)
    except (ConfigError, DatasetError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Dataset written to {path}")
    manifest = json.loads((path / "dataset_manifest.json").read_text(encoding="utf-8"))
    c = manifest["counts"]
    print(f"experiments={c['experiments']} raw={c['raw_messages']} train={c['train_samples']} test={c['test_samples']}")
    if manifest["coverage_warnings"]:
        print(f"coverage warnings: {len(manifest['coverage_warnings'])} (see dataset_manifest.json)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
