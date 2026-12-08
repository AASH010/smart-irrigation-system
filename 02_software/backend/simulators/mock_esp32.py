"""Full ESP32 simulator (stateful plant + pump) publishing canonical telemetry over MQTT.

Replaces the earlier random-value publisher. Differences:

* moisture evolves over time (falls when idle, rises while watering);
* it subscribes to the pump-command topic, validates and applies commands,
  publishes an acknowledgement (command_id, accepted/rejected, reported state)
  and reports the pump state in the following telemetry;
* every canonical field is published (numeric or null NPK);
* deterministic with --seed, configurable with --interval / --speedup;
* uses the same MQTT_* environment variables as the subscriber and health check.

Examples
    python -m simulators.mock_esp32                      # scenario "normal"
    python -m simulators.mock_esp32 --list
    python -m simulators.mock_esp32 --scenario drying --interval 2 --speedup 30
    python -m simulators.mock_esp32 --scenario manual_user_on --api-base http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import os
import signal
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

from config import api_auth_token, mqtt_config  # noqa: E402
from services.mqtt_bus import PahoBus  # noqa: E402
from simulators.scenarios import SCENARIOS, get_scenario  # noqa: E402
from simulators.station_runner import StationRunner  # noqa: E402


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="AeroSoil full ESP32 simulator")
    parser.add_argument("--scenario", default="normal")
    parser.add_argument("--list", action="store_true", help="list scenarios and exit")
    parser.add_argument("--interval", type=float, default=float(os.getenv("SIM_INTERVAL_S", "5")),
                        help="seconds between telemetry publishes")
    parser.add_argument("--speedup", type=float, default=float(os.getenv("SIM_SPEEDUP", "1")),
                        help="simulated seconds per real second (physics only)")
    parser.add_argument("--seed", type=int, default=None, help="random seed (default: scenario seed)")
    parser.add_argument("--device-id", default=os.getenv("SIM_DEVICE_ID"))
    parser.add_argument("--cycles", type=int, default=None, help="stop after N publish cycles")
    parser.add_argument("--api-base", default=os.getenv("SIM_API_BASE"),
                        help="backend URL; lets user_behavior scenarios answer alerts")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    load_dotenv()
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [SIM] %(message)s")

    if args.list:
        for name, scenario in SCENARIOS.items():
            print(f"{name:20s} {scenario.description}")
        return 0

    scenario = get_scenario(args.scenario)
    changes = {}
    if args.seed is not None:
        changes["seed"] = args.seed
    if args.device_id:
        changes["device_id"] = args.device_id
    if changes:
        scenario = dataclasses.replace(scenario, station=dataclasses.replace(scenario.station, **changes))

    cfg = mqtt_config()
    runner = StationRunner(
        PahoBus(cfg, client_id=f"aerosoil-sim-{scenario.station.device_id}"), scenario,
        telemetry_topic=cfg.telemetry_topic, pump_topic=cfg.pump_topic, ack_topic=cfg.pump_ack_topic,
        speedup=args.speedup, api_base=args.api_base, api_token=api_auth_token(),
    )

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    runner.start()
    try:
        runner.run_forever(args.interval, stop, max_cycles=args.cycles)
    finally:
        runner.stop()
        logging.info("Simulator stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
