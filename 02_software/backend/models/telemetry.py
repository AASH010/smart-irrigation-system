from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    FiniteFloat,
)

# Version of schemas/telemetry.schema.json that this model implements.
SCHEMA_VERSION = 2


class StrictModel(BaseModel):
    """Base model with strict types and no extra fields."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
    )


# Accept integers and finite decimals without strings or booleans.
SensorNumber = Annotated[int, Field(strict=True)] | FiniteFloat


class SensorReadings(StrictModel):
    """Ranges follow schemas/telemetry.schema.json (the single source of truth)."""

    soil_moisture_pct: Annotated[
        SensorNumber,
        Field(ge=0, le=100),
    ]

    soil_temperature_c: Annotated[
        SensorNumber,
        Field(ge=-40, le=80),
    ]

    # Electrical conductivity in uS/cm, passed through as the sensor reports it.
    # null means "not available", never zero.
    soil_ec_us_cm: Annotated[
        SensorNumber,
        Field(ge=0, le=20000),
    ] | None

    # Full pH scale (the sensor itself measures 3.0 to 9.0).
    soil_ph: Annotated[
        SensorNumber,
        Field(ge=0, le=14),
    ]

    nitrogen_mg_kg: Annotated[SensorNumber, Field(ge=0, le=1999)] | None
    phosphorus_mg_kg: Annotated[SensorNumber, Field(ge=0, le=1999)] | None
    potassium_mg_kg: Annotated[SensorNumber, Field(ge=0, le=1999)] | None


class ActuatorStates(StrictModel):
    pump_state: StrictBool


class Telemetry(StrictModel):
    schema_version: Literal[2]
    device_id: Annotated[StrictStr, Field(min_length=1)]
    # Unix seconds (UTC) from the device clock, synchronised through NTP.
    timestamp: Annotated[StrictInt, Field(ge=1)]
    sensors: SensorReadings
    actuators: ActuatorStates
