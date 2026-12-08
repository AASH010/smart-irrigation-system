"""AeroSoil soil-moisture forecaster (master plan stages 06 to 07).

Predicts the soil moisture N minutes ahead (N = the ``ai_forecast_horizon_minutes`` setting: 15, 30 or 60) from the
recent telemetry history, the pump state and the plant profile's start/stop thresholds. It only forecasts; the
decision layer and the rule-based controller stay separate (plan rule 10).
"""

MODEL_NAME = "soil_moisture_forecaster"
HORIZONS_MIN = (15, 30, 60)
