"""Named scenarios for the full simulator (plan section 1.3).

A scenario = station parameters + a small *behaviour* that shapes what is
published (stale, invalid, duplicate, conflict, burst, disconnect). The
AUTO/MANUAL scenarios only prepare the physical situation; the system under
test (backend) produces the alerts/commands, and ``user_behavior`` can make
the simulator play the user through the HTTP API.

AI scenarios are tuned for the *placeholder* model context of the dev seed
(Soil Humidity 45, Time 55). With the shipped model the output is dominated by
those two inputs, not by moisture, so treat ``auto_recommend_*`` as
"physical situation" presets, not as guaranteed model outputs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from simulators.esp32_station import StationConfig


@dataclass(frozen=True)
class Behavior:
    stale_after_messages: int | None = None   # stop publishing telemetry after N messages
    invalid_every: int | None = None          # every Nth message is out of range
    missing_field_every: int | None = None    # every Nth message lacks a required field
    duplicate: bool = False                   # publish every reading twice
    conflict: bool = False                    # republish same timestamp with different data
    burst: int | None = None                  # publish N readings back-to-back each cycle
    disconnect_every: int | None = None       # every N cycles disconnect for ``disconnect_cycles``
    disconnect_cycles: int = 3
    user_behavior: str | None = None          # respond_on | respond_off (needs an API base URL)


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    station: StationConfig = field(default_factory=StationConfig)
    behavior: Behavior = field(default_factory=Behavior)


def _s(**kw: Any) -> StationConfig:
    return StationConfig(**kw)


SCENARIOS: dict[str, Scenario] = {s.name: s for s in [
    Scenario("normal", "Full valid telemetry including NPK", _s()),
    Scenario("drying", "Moisture trends downward quickly", _s(initial_moisture=55.0, evaporation_pct_per_min=3.0)),
    Scenario("watering", "Pump is ON and moisture rises",
             _s(initial_moisture=40.0, initial_pump_state=True, watering_gain_pct_per_min=6.0)),
    Scenario("manual_no_response", "Soil dries to the start threshold; nobody answers the alert",
             _s(initial_moisture=38.0, evaporation_pct_per_min=3.0)),
    Scenario("manual_user_on", "Soil dries; the simulated user turns the pump ON when alerted",
             _s(initial_moisture=38.0, evaporation_pct_per_min=3.0), Behavior(user_behavior="respond_on")),
    Scenario("manual_user_off", "Pump running; the simulated user turns it OFF at the stop alert",
             _s(initial_moisture=55.0, initial_pump_state=True, watering_gain_pct_per_min=6.0),
             Behavior(user_behavior="respond_off")),
    Scenario("auto_recommend_on", "Dry soil: situation in which AUTO should be asked to water",
             _s(initial_moisture=20.0, evaporation_pct_per_min=0.2)),
    Scenario("auto_recommend_off", "Pump on and soil nearly wet: situation in which AUTO should stop",
             _s(initial_moisture=58.0, initial_pump_state=True, watering_gain_pct_per_min=6.0)),
    Scenario("low_confidence", "Sensor combination that gave a 2/3 vote with the placeholder context",
             _s(initial_moisture=55.0, temperature_c=15.0, evaporation_pct_per_min=0.0)),
    Scenario("stale_sensor", "Telemetry stops after a few messages", _s(),
             Behavior(stale_after_messages=3)),
    Scenario("invalid_sensor", "Periodic out-of-range and incomplete readings", _s(),
             Behavior(invalid_every=3, missing_field_every=5)),
    Scenario("npk_unavailable", "NPK sensors report null (not zero)", _s(npk=None)),
    Scenario("ec_unavailable", "EC reports null (not zero)", _s(ec_us_cm=None)),
    Scenario("mqtt_disconnect", "Connection drops and returns", _s(),
             Behavior(disconnect_every=6, disconnect_cycles=3)),
    Scenario("duplicate", "Same device/timestamp/data published twice", _s(), Behavior(duplicate=True)),
    Scenario("conflict", "Same device/timestamp published with different data", _s(), Behavior(conflict=True)),
    Scenario("burst", "High-volume batch every cycle", _s(), Behavior(burst=50)),
]}


def get_scenario(name: str) -> Scenario:
    try:
        return SCENARIOS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown scenario {name!r}. Available: {', '.join(sorted(SCENARIOS))}") from exc
