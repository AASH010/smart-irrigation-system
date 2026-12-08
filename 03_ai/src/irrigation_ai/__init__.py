"""AeroSoil AI v2 (plan change 001): Time-to-Start-Threshold, Watering Need Prediction, and no-irrigation Moisture Forecasting.

The AI only predicts and recommends. Actual start/stop threshold events and every pump command belong to the Backend
rule-based layer; nothing in this package sends commands.
"""

HORIZONS_MIN = (15, 30, 60)
CAP_MIN = 240.0          # time-to-start is modelled up to this many minutes; longer means ">= CAP_MIN"
LOOKBACKS_MIN = (5, 15)
TOLERANCE_FACTOR = 1.5   # a lookback/target reading must lie within 1.5 x telemetry interval of the wanted instant
DATA_SOURCE_NOTE = "simulator data (prototype); not field-validated"
