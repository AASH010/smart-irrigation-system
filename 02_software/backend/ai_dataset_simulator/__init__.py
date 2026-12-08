"""AeroSoil AI Dataset Simulator (master plan, phase 01).

A standalone dataset generator. It REUSES the physics and the telemetry
payload builder of the main simulator (``simulators.esp32_station``) by
importing them read-only; it never edits the main simulator, never talks to
the backend database and never touches the real user's plant profile.

    python -m ai_dataset_simulator --out ./ai_dataset_output
"""

GENERATOR_VERSION = "1.0.0"
DATASET_SCHEMA_VERSION = "1.0"
DATA_SOURCE = "simulator"
