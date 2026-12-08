"""Run configuration and the (seeded, reproducible) experiment matrix.

Everything numeric here is a SIMULATOR EXPERIMENT VALUE (plan section 3.2), not
an agronomic recommendation. The final size of the dataset is NOT decided here:
the defaults are pilot-sized (plan section 6: run a pilot, review coverage, then
decide how many experiments are needed).
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import asdict, dataclass, field
from typing import Any

from ai_dataset_simulator.profile import InternalPlantProfile
from simulators.scenarios import SCENARIOS

# Plan 3.3: only the "physical situation" scenarios feed the training dataset.
TRAINING_SCENARIOS = ("normal", "drying", "watering", "auto_recommend_on", "auto_recommend_off")
# Plan change 001: counterfactual training scenario for "moisture forecast assuming the pump stays OFF". The pump driver
# never starts the pump, so every target is a true no-irrigation value. It is opt-in (never part of the default tuple, so
# datasets generated before the change keep their experiment-matrix fingerprint).
NO_IRRIGATION_SCENARIO = "no_irrigation"
# Reliability scenarios are NOT mixed into the training dataset (plan 3.3).
RELIABILITY_SCENARIOS = (
    "stale_sensor", "invalid_sensor", "mqtt_disconnect", "duplicate", "conflict", "burst",
    "npk_unavailable", "ec_unavailable",
)

MATRIX_VERSION = "2.1"
# 2.0 (stage 04 pilot review): wider threshold ranges, wet/dry initial extremes in `normal`/`drying`, longer pump
# runtimes and daily caps, 8-hour experiments. 1.0 covered only 20-70 % moisture; see docs/ai_plan/STAGE_04_EXPERIMENT_MATRIX.md.

EVAPORATION_CLASSES = {"slow": (0.05, 0.15), "medium": (0.15, 0.40), "fast": (0.40, 0.90)}  # % per minute
GAIN_CLASSES = {"low": (0.8, 2.0), "medium": (2.0, 4.0), "high": (4.0, 7.0)}  # % per minute (at dry soil)
NOISE_LEVELS_PCT = (0.0, 0.05, 0.15, 0.40)
START_RANGE_PCT = (15.0, 55.0)
HYSTERESIS_GAP_RANGE_PCT = (15.0, 45.0)
STOP_CAP_PCT = 95.0
MAX_RUNTIME_CHOICES_S = (300, 600, 900, 1800, 3600)
DAILY_CAP_CHOICES_S = (None, 3600, 7200, 14400)
TEMPERATURE_RANGE_C = (10.0, 38.0)

_PLANT_TYPES = ("simulated_leafy", "simulated_fruiting", "simulated_root")
_GROWTH_STAGES = ("simulated_seedling", "simulated_vegetative", "simulated_mature")
_SOIL_TYPES = ("simulated_sandy", "simulated_loam", "simulated_clay")
_CONTEXTS = ("simulated_indoor", "simulated_greenhouse", "simulated_outdoor")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class DatasetConfig:
    seed: int = 20260
    experiments_per_scenario: int = 8
    scenarios: tuple[str, ...] = TRAINING_SCENARIOS
    duration_min: int = 480
    telemetry_interval_s: int = 60
    interval_jitter_s: int = 2
    noise_model: str = "state"            # "state": noise perturbs the soil (main simulator); "measurement": noise is on the reading
    device_id: str = "ai_dataset_sim_01"
    base_epoch: int = 1_780_000_000        # simulated clock origin (no wall clock is used)
    horizons_min: tuple[int, ...] = (15, 30, 60)
    primary_horizon_min: int = 30
    lookbacks_min: tuple[int, ...] = (5, 15)
    test_fraction: float = 0.25
    split_seed: int | None = None          # defaults to ``seed``

    def validate(self) -> "DatasetConfig":
        if self.experiments_per_scenario < 1:
            raise ConfigError("experiments_per_scenario must be >= 1")
        if not self.scenarios:
            raise ConfigError("at least one scenario is required")
        for name in self.scenarios:
            if name in RELIABILITY_SCENARIOS:
                raise ConfigError(
                    f"scenario {name!r} is a reliability/fault scenario; plan section 3.3 keeps those out of "
                    f"the training dataset. Allowed: {', '.join(TRAINING_SCENARIOS)}")
            if name == NO_IRRIGATION_SCENARIO:
                continue
            if name not in TRAINING_SCENARIOS or name not in SCENARIOS:
                raise ConfigError(f"unknown scenario {name!r}. Allowed: {', '.join(TRAINING_SCENARIOS)}")
        if len(set(self.scenarios)) != len(self.scenarios):
            raise ConfigError("duplicate scenario names")
        if self.telemetry_interval_s < 5:
            raise ConfigError("telemetry_interval_s must be >= 5")
        if not 0 <= self.interval_jitter_s < self.telemetry_interval_s / 2:
            raise ConfigError("interval_jitter_s must be >= 0 and less than half of telemetry_interval_s")
        if self.duration_min < 1:
            raise ConfigError("duration_min must be >= 1")
        if not self.horizons_min or any(h < 1 for h in self.horizons_min):
            raise ConfigError("horizons_min must contain positive minutes")
        if self.primary_horizon_min not in self.horizons_min:
            raise ConfigError("primary_horizon_min must be one of horizons_min")
        if not self.lookbacks_min or any(w < 1 for w in self.lookbacks_min):
            raise ConfigError("lookbacks_min must contain positive minutes")
        for minutes in (*self.horizons_min, *self.lookbacks_min):
            if minutes * 60 < 2 * self.telemetry_interval_s:
                raise ConfigError(f"{minutes} min is shorter than two telemetry intervals")
        if max(self.horizons_min) * 60 >= self.duration_min * 60:
            raise ConfigError("the longest forecast horizon must be shorter than the experiment duration")
        if not 0.0 < self.test_fraction < 1.0:
            raise ConfigError("test_fraction must be between 0 and 1 (exclusive)")
        if self.noise_model not in ("state", "measurement"):
            raise ConfigError("noise_model must be 'state' or 'measurement'")
        if not self.device_id:
            raise ConfigError("device_id is required")
        return self

    @property
    def effective_split_seed(self) -> int:
        return self.seed if self.split_seed is None else self.split_seed

    @property
    def tolerance_s(self) -> float:
        """How far a reading may be from the wanted instant before it is not used (never interpolated)."""
        return 1.5 * self.telemetry_interval_s

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["split_seed"] = self.effective_split_seed
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DatasetConfig":
        known = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        unknown = set(data) - known
        if unknown:
            raise ConfigError(f"unknown config keys: {', '.join(sorted(unknown))}")
        data = dict(data)
        for key in ("scenarios", "horizons_min", "lookbacks_min"):
            if key in data:
                data[key] = tuple(data[key])
        return cls(**data).validate()


@dataclass(frozen=True)
class ExperimentSpec:
    experiment_id: str
    index: int
    scenario: str
    seed: int
    profile: InternalPlantProfile
    initial_moisture: float
    initial_pump_state: bool
    evaporation_class: str
    evaporation_pct_per_min: float
    gain_class: str
    watering_gain_pct_per_min: float
    temperature_c: float
    temperature_amplitude_c: float
    temperature_period_min: float
    temperature_phase_rad: float
    noise_pct: float
    ph: float
    ec_us_cm: float
    npk: tuple[float, float, float]
    telemetry_interval_s: int
    interval_jitter_s: int
    duration_s: int
    start_epoch: int
    device_id: str
    noise_model: str = "state"
    pump_driver: str = "sim_hysteresis_driver"  # simulation stand-in, NOT the backend controller


def derive_seed(master: int, *parts: object) -> int:
    digest = hashlib.sha256(":".join([str(master), *map(str, parts)]).encode()).digest()
    return int.from_bytes(digest[:4], "big") % (2**31 - 1)


def matrix_checksum(specs: list["ExperimentSpec"]) -> str:
    """Fingerprint of the whole experiment matrix (same config + seed => same fingerprint)."""
    import json
    from dataclasses import asdict as _asdict
    blob = json.dumps([_asdict(s) for s in specs], sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def _round_half(value: float) -> float:
    return round(value * 2) / 2


def _initial_conditions(scenario: str, j: int, start: float, stop: float, rng: random.Random) -> tuple[float, bool]:
    """Initial moisture and pump state, relative to the experiment's thresholds."""
    if scenario == "normal":
        if j % 3 == 2:                                                   # wet / dry extremes (after rain, very dry soil)
            return rng.uniform(5.0, 95.0), bool(j % 2)
        return rng.uniform(start + 2.0, stop - 2.0), bool(j % 2)          # pump starts OFF / ON alternately
    if scenario == "drying":
        return rng.uniform(stop - 10.0, min(stop + 25.0, 98.0)), False
    if scenario == "watering":
        return rng.uniform(max(5.0, start - 15.0), start + 3.0), True
    if scenario == NO_IRRIGATION_SCENARIO:
        return rng.uniform(start + 1.0, 98.0), False                     # pump never starts: full moisture range above the start threshold
    if scenario == "auto_recommend_on":
        return rng.uniform(start + 0.5, start + 4.0), False
    if scenario == "auto_recommend_off":
        return rng.uniform(stop - 6.0, stop - 0.5), True
    raise ConfigError(f"no initial-condition rule for scenario {scenario!r}")


def plan_experiments(cfg: DatasetConfig) -> list[ExperimentSpec]:
    """The experiment matrix. Same config + seed -> identical list (plan 6, reproducible)."""
    cfg.validate()
    specs: list[ExperimentSpec] = []
    index = 0
    duration_s = cfg.duration_min * 60
    # Each experiment gets its own simulated day so experiments never overlap in time.
    day_s = max(86_400, duration_s + 3_600)

    for scenario in cfg.scenarios:
        for j in range(cfg.experiments_per_scenario):
            index += 1
            seed = derive_seed(cfg.seed, scenario, j)
            rng = random.Random(f"{cfg.seed}:{scenario}:{j}:params")

            # Categorical dimensions are cycled so coverage is guaranteed even for small runs.
            evap_names = ("fast", "medium", "fast") if scenario == "drying" else tuple(EVAPORATION_CLASSES)
            evap_class = evap_names[j % len(evap_names)]
            gain_names = tuple(GAIN_CLASSES)
            gain_class = gain_names[(j + j // 3) % len(gain_names)]
            noise = NOISE_LEVELS_PCT[j % len(NOISE_LEVELS_PCT)]

            start = _round_half(rng.uniform(*START_RANGE_PCT))
            gap = _round_half(rng.uniform(*HYSTERESIS_GAP_RANGE_PCT))
            stop = min(start + gap, STOP_CAP_PCT)
            moisture, pump_on = _initial_conditions(scenario, j, start, stop, rng)

            max_runtime = rng.choice(MAX_RUNTIME_CHOICES_S)
            profile = InternalPlantProfile(
                profile_id=f"sim-profile-{index:04d}",
                version=1,
                name=f"Experiment profile {index:04d} ({scenario})",
                moisture_start_pct=start,
                moisture_stop_pct=stop,
                sensor_freshness_s=max(60, 3 * cfg.telemetry_interval_s),
                max_runtime_s=max_runtime,
                min_off_s=rng.choice((60, 120, 300)),
                manual_assist_start_grace_s=rng.choice((30, 60, 120)),
                manual_assist_stop_grace_s=rng.choice((15, 30, 60)),
                daily_cap_s=rng.choice(DAILY_CAP_CHOICES_S),
                plant_type=_PLANT_TYPES[j % 3],
                growth_stage=_GROWTH_STAGES[(j // 3) % 3],
                soil_type=_SOIL_TYPES[(j + 1) % 3],
                growing_context=_CONTEXTS[(j + 2) % 3],
            ).validate()

            specs.append(ExperimentSpec(
                experiment_id=f"exp-{index:04d}",
                index=index,
                scenario=scenario,
                seed=seed,
                profile=profile,
                initial_moisture=round(min(99.0, max(1.0, moisture)), 2),
                initial_pump_state=pump_on,
                evaporation_class=evap_class,
                evaporation_pct_per_min=round(rng.uniform(*EVAPORATION_CLASSES[evap_class]), 3),
                gain_class=gain_class,
                watering_gain_pct_per_min=round(rng.uniform(*GAIN_CLASSES[gain_class]), 3),
                temperature_c=round(rng.uniform(*TEMPERATURE_RANGE_C), 2),
                temperature_amplitude_c=round(rng.uniform(0.0, 6.0), 2),
                temperature_period_min=round(rng.uniform(120.0, 480.0), 1),
                temperature_phase_rad=round(rng.uniform(0.0, 2 * math.pi), 4),
                noise_pct=noise,
                ph=round(rng.uniform(5.5, 7.5), 2),
                ec_us_cm=round(rng.uniform(400.0, 2500.0), 1),
                npk=(round(rng.uniform(20, 80), 1), round(rng.uniform(10, 50), 1), round(rng.uniform(15, 70), 1)),
                telemetry_interval_s=cfg.telemetry_interval_s,
                interval_jitter_s=cfg.interval_jitter_s,
                duration_s=duration_s,
                start_epoch=cfg.base_epoch + (index - 1) * day_s,
                device_id=cfg.device_id,
                noise_model=cfg.noise_model,
                **({"pump_driver": "none"} if scenario == NO_IRRIGATION_SCENARIO else {}),
            ))
    return specs
