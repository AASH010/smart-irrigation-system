# Time-to-Start-Threshold and Watering Need (version 1.0.0)

Minutes until moisture reaches the start threshold (P10/P50/P90) and calibrated probabilities for 15/30/60 minutes. Applies only while the pump is OFF and moisture is above the threshold.

- Training data: simulator only (simulator data (prototype); not field-validated). Not validated on real agricultural data; no field accuracy is claimed.
- Features: soil_moisture_pct, soil_temperature_c, moisture_change_5m, moisture_change_15m, moisture_rate_5m_pct_per_min, moisture_rate_15m_pct_per_min, minutes_since_last_watering, no_watering_in_history, pump_state_duration_min, pump_state_duration_censored, margin_to_start_pct, trend_eta_min.
- Verified loading: SHA-256 `4794910d05319a4f...`, scikit-learn 1.9.1 (a different major.minor is refused).
- Evaluation: `03_ai/reports/stage07b/EVALUATION_V2.md` (independent holdout runs, criteria fixed beforehand).
- The model only predicts. It never sends commands; actual threshold events and pump control belong to the Backend rule-based layer.
- Known limits: see `02_software/backend/docs/ai_plan/STAGE_06B_07B_NEW_TASK_MODELS.md` (ranges too narrow far from the threshold, weaker right after watering, regular simulator physics).
