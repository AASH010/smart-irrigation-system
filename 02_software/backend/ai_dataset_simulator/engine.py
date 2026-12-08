"""Runs ONE experiment: simulated station + a stand-in pump driver, in simulated time.

* Plant physics and the canonical telemetry payload come from the main
  simulator's ``SimulatedStation`` (imported, never modified; its config is copied).
* No wall clock and no sleeping: timestamps come from the experiment's own
  simulated clock, so runs are fast and reproducible.
* ``pump_state`` changes come from a simple hysteresis driver that honours the
  profile's start/stop thresholds, ``max_runtime_s``, ``min_off_s`` and
  ``daily_cap_s``. It exists only so the data contains drying, watering and
  transitions. It is NOT the backend Pump Controller and not a model target.
"""

from __future__ import annotations

import json
import math
import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from ai_dataset_simulator import DATA_SOURCE
from ai_dataset_simulator.matrix import NO_IRRIGATION_SCENARIO, ExperimentSpec
from models.telemetry import Telemetry
from simulators.esp32_station import SimulatedStation, with_overrides
from simulators.scenarios import get_scenario

DRYING_MIN_SECONDS = 600     # a drying phase = at least this long with pump OFF and falling moisture
WATERING_MIN_SECONDS = 300   # a watering phase = at least this long with pump ON and rising moisture

RAW_COLUMNS = (
    "experiment_id", "seq", "device_id", "schema_version", "timestamp",
    "soil_moisture_pct", "soil_temperature_c", "soil_ec_us_cm", "soil_ph",
    "nitrogen_mg_kg", "phosphorus_mg_kg", "potassium_mg_kg", "pump_state",
    "profile_id", "profile_version", "data_source", "valid", "reject_reason",
)


@dataclass
class ExperimentResult:
    spec: ExperimentSpec
    rows: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)

    def valid_rows(self) -> list[dict[str, Any]]:
        return [row for row in self.rows if row["valid"]]


def _reject_reason(exc: ValidationError) -> str:
    return ";".join(f"{'.'.join(str(p) for p in e['loc'])}:{e['type']}" for e in exc.errors())


def _temperature_at(spec: ExperimentSpec, t_s: float) -> float:
    wave = math.sin(2 * math.pi * (t_s / 60.0) / spec.temperature_period_min + spec.temperature_phase_rad)
    return round(spec.temperature_c + spec.temperature_amplitude_c * wave, 2)


def run_experiment(spec: ExperimentSpec) -> ExperimentResult:
    base = get_scenario("normal" if spec.scenario == NO_IRRIGATION_SCENARIO else spec.scenario).station  # read-only basis; with_overrides returns a COPY
    config = with_overrides(
        base,
        device_id=spec.device_id,
        seed=spec.seed,
        initial_moisture=spec.initial_moisture,
        temperature_c=spec.temperature_c,
        ph=spec.ph,
        ec_us_cm=spec.ec_us_cm,
        npk=spec.npk,
        evaporation_pct_per_min=spec.evaporation_pct_per_min,
        watering_gain_pct_per_min=spec.watering_gain_pct_per_min,
        # "state": the main simulator perturbs the soil every step (a random walk that grows with the number of steps).
        # "measurement": the soil is noise-free and the noise is added to the READING, like a real sensor.
        noise_pct=spec.noise_pct if spec.noise_model == "state" else 0.0,
        initial_pump_state=spec.initial_pump_state,
    )
    station = SimulatedStation(config)
    jitter_rng = random.Random(f"{spec.seed}:interval-jitter")
    sensor_rng = random.Random(f"{spec.seed}:measurement-noise")
    profile = spec.profile

    result = ExperimentResult(spec=spec)
    reasons: Counter[str] = Counter()
    stop_reasons: Counter[str] = Counter()
    on_events = 0
    transitions = 0
    drying_s = 0.0
    watering_s = 0.0

    pump_on_since: float | None = 0.0 if station.pump_state else None
    last_off_at = -math.inf
    daily_on_s: Counter[int] = Counter()

    steps = spec.duration_s // spec.telemetry_interval_s
    prev_t = 0
    prev_moisture: float | None = None
    prev_pump: bool | None = None

    for k in range(steps + 1):
        jitter = jitter_rng.randint(-spec.interval_jitter_s, spec.interval_jitter_s) if (k > 0 and spec.interval_jitter_s) else 0
        t = k * spec.telemetry_interval_s + jitter
        now = spec.start_epoch + t

        station.config.temperature_c = _temperature_at(spec, t)
        if k > 0:
            station.step(t - prev_t)
        payload = station.telemetry(now)
        if spec.noise_model == "measurement":  # firmware resolution is 0.1 % (SCALE_MOISTURE_DIVISOR = 10)
            reading = station.moisture + (sensor_rng.gauss(0.0, spec.noise_pct) if spec.noise_pct else 0.0)
            payload["sensors"]["soil_moisture_pct"] = round(min(100.0, max(0.0, reading)), 1)

        valid, reason = True, ""
        try:
            Telemetry.model_validate(payload)
        except ValidationError as exc:
            valid, reason = False, _reject_reason(exc)
            reasons[reason] += 1

        s, a = payload["sensors"], payload["actuators"]
        result.rows.append({
            "experiment_id": spec.experiment_id, "seq": k, "device_id": payload["device_id"],
            "schema_version": payload["schema_version"], "timestamp": payload["timestamp"],
            "soil_moisture_pct": s["soil_moisture_pct"], "soil_temperature_c": s["soil_temperature_c"],
            "soil_ec_us_cm": s["soil_ec_us_cm"], "soil_ph": s["soil_ph"],
            "nitrogen_mg_kg": s["nitrogen_mg_kg"], "phosphorus_mg_kg": s["phosphorus_mg_kg"],
            "potassium_mg_kg": s["potassium_mg_kg"], "pump_state": a["pump_state"],
            "profile_id": profile.profile_id, "profile_version": profile.version,
            "data_source": DATA_SOURCE, "valid": valid, "reject_reason": reason,
        })

        # --- bookkeeping of what happened since the previous reading --------
        moisture = s["soil_moisture_pct"]
        if prev_moisture is not None and prev_pump is not None:
            dt = t - prev_t
            if prev_pump and moisture > prev_moisture:
                watering_s += dt
            if (not prev_pump) and moisture < prev_moisture:
                drying_s += dt
            if a["pump_state"] != prev_pump:
                transitions += 1

        # --- stand-in pump driver: decision applies to the NEXT interval ----
        day = t // 86_400
        if station.pump_state:
            runtime = t - (pump_on_since if pump_on_since is not None else t)
            stop_reason = None
            if moisture >= profile.moisture_stop_pct:
                stop_reason = "stop_threshold"
            elif runtime >= profile.max_runtime_s:
                stop_reason = "max_runtime"
            elif profile.daily_cap_s is not None and daily_on_s[day] + runtime >= profile.daily_cap_s:
                stop_reason = "daily_cap"
            if stop_reason:
                daily_on_s[day] += runtime
                station.pump_state = False
                pump_on_since, last_off_at = None, float(t)
                stop_reasons[stop_reason] += 1
        else:
            allowed = (t - last_off_at) >= profile.min_off_s and (
                profile.daily_cap_s is None or daily_on_s[day] < profile.daily_cap_s)
            if moisture <= profile.moisture_start_pct and allowed and spec.pump_driver != "none":
                station.pump_state = True
                pump_on_since = float(t)
                on_events += 1

        prev_t, prev_moisture, prev_pump = t, moisture, a["pump_state"]

    moistures = [row["soil_moisture_pct"] for row in result.rows]
    stamps = [row["timestamp"] for row in result.rows]
    result.summary = {
        "messages_total": len(result.rows),
        "valid_messages": sum(1 for r in result.rows if r["valid"]),
        "rejected_messages": sum(1 for r in result.rows if not r["valid"]),
        "rejection_reasons": dict(sorted(reasons.items())),
        "start_epoch": stamps[0],
        "end_epoch": stamps[-1],
        "duration_s": stamps[-1] - stamps[0],
        "timestamps_strictly_increasing": all(b > a for a, b in zip(stamps, stamps[1:])),
        "pump_transitions": transitions,
        "pump_on_events": on_events + (1 if spec.initial_pump_state else 0),
        "pump_stop_reasons": dict(sorted(stop_reasons.items())),
        "drying_seconds": round(drying_s),
        "watering_seconds": round(watering_s),
        "has_drying_phase": drying_s >= DRYING_MIN_SECONDS,
        "has_watering_phase": watering_s >= WATERING_MIN_SECONDS,
        "min_moisture_pct": min(moistures),
        "max_moisture_pct": max(moistures),
    }
    return result


def reasons_json(summary: dict[str, Any]) -> str:
    return json.dumps(summary["rejection_reasons"], sort_keys=True)
