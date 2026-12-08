"""Seed a SIMULATION-ONLY plant profile and model context.

The plan forbids inventing agronomic values, so the application never creates a
profile by itself: AUTO stays blocked and pump ON is refused until a real,
validated profile is saved. For development with the simulator this script
saves clearly labelled *placeholders* (``source = default``) so the whole flow
can be exercised. Replace them through ``PUT /api/plant/profile`` after
calibration with the real plant, soil, sensor placement and pump.

    python -m tools.seed_dev_environment            # profile + model context
    python -m tools.seed_dev_environment --mode MANUAL
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

from database.app_database import init_app_database  # noqa: E402
from services import settings_service  # noqa: E402

# PLACEHOLDERS for the simulator. Not recommendations for any real plant.
DEV_PROFILE = {
    "name": "Simulator placeholder profile",
    "plant_type": "simulated",
    "notes": "Development placeholders. Calibrate with the real plant, soil, sensors and pump.",
    "moisture_start_pct": 35.0,
    "moisture_stop_pct": 60.0,
    "sensor_freshness_s": 60,
    "max_runtime_s": 120,
    "min_off_s": 30,
    "manual_assist_start_grace_s": 60,
    "manual_assist_stop_grace_s": 30,
    "daily_cap_s": 600,
    "source": "default",
}

def main(argv=None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=settings_service.MODES, default=None)
    args = parser.parse_args(argv)

    init_app_database()
    saved = settings_service.save_profile(DEV_PROFILE, actor="seed_dev_environment")
    print(f"Saved SIMULATION placeholder profile v{saved['version']} (source=default).")

    if args.mode:
        settings_service.persist_mode(args.mode, actor="seed_dev_environment", reason="dev seed")
        print(f"Mode set to {args.mode}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
