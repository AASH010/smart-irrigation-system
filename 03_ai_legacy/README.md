# AeroSoil AI (legacy model)

> **Legacy.** This folder holds the previous pump ON/OFF KNN classifier. It is kept unchanged and is still the model the backend loads
> (`config.py` points here) until the new soil-moisture forecaster in `03_ai/` is integrated (master plan stage 09).
> It was renamed from `03_ai` to `03_ai_legacy`; nothing inside it was modified except the paths in this README.

> **Status: AI work is paused.** Decision: finish the software, simulator and hardware first, run them to
> collect real data from the SN-3002-TR-ECTH sensor, then build a new model on that data. Nothing below
> changes the current model; it describes why it cannot be trusted on the real hardware.
> The telemetry schema v2 now includes EC (`soil_ec_us_cm`). The current model does not use it, and the
> new model's feature contract should be written against `02_software/backend/schemas/telemetry.schema.json`.

Pump-state recommender (`ON` / `OFF` + a confidence score). It only **recommends**: it never
publishes MQTT commands (a test enforces that). The backend validates every recommendation and only
the Pump Controller can act on it.

## Contents

| Path | Purpose |
|---|---|
| `models/watering_knn (1) (1).joblib` | Trained pipeline: `IterativeImputer` → `MinMaxScaler(-1,1)` → `KNeighborsClassifier(k=3)` |
| `models/feature_contract.json` | **Authoritative contract**: pinned model SHA-256, training scikit-learn version, the 14 feature names in exact order, where each value comes from, units, verification status, training ranges |
| `src/model_loader.py` | Loads the artifact only if the SHA-256 matches and the version is compatible |
| `src/feature_adapter.py` | Maps canonical telemetry (+ operator context) to the model's feature vector |
| `src/predictor.py` | Runs inference and returns a typed `Recommendation` |
| `src/evaluate_confidence.py` | Reproducible held-out evaluation used to choose the confidence threshold |
| `notebooks/` | Original training notebook (unchanged) |

## Audit findings (read before trusting AUTO)

1. **Two required model inputs do not exist in the telemetry.** The model uses 14 columns. The ESP32
   contract provides soil moisture, soil temperature, pH and NPK. `Soil Humidity` and `Time` (units and
   meaning unknown: dataset ranges 20–70 and 0–110, not a clock time) have no source. The notebook treats
   all four first columns as "ESP32 sensors", so firmware presumably is meant to send them.
   The backend therefore does **not** guess them. They are supplied explicitly via
   `PUT /api/ai/context` (audited), and AUTO is blocked (`context_missing:*`) until they are set.
2. **This matters a lot.** Retraining the same pipeline on a stratified 70/30 split (`evaluate_confidence.py`):

   | Situation | Held-out accuracy |
   |---|---|
   | All dataset columns present | 91.9 % |
   | The 4 core columns present (what the contract requires) | 94.2 % |
   | Moisture + temperature real, `Soil Humidity`/`Time` replaced by constants | **65.8 %** |

   These figures come from re-training the notebook's configuration (the shipped artifact itself cannot run
   under the scikit-learn available in the audit environment, see point 5). With placeholder constants the
   output is dominated by those constants, not by moisture: that pipeline answered `ON` for almost every
   moisture level from 5 % to 85 % at 25–35 °C. The backend's "soil already wet" guard rejects an `ON` when
   moisture is at or above the stop threshold; treat AUTO with placeholders as a **pipeline test, not an
   irrigation controller**.
3. **Confidence is a vote share.** With k = 3 only `0.667` and `1.0` exist. On the held-out split,
   `1.0` predictions were 98.0 % accurate (4-column case 98.8 %), `0.667` only 68–69 %. The default
   threshold is therefore `0.9` (unanimous vote). It is a score, not a calibrated probability; the UI should
   say "model confidence".
4. **Only 2.2 % of training rows have pH/N/P/K**, and 76 % lack the weather columns. Those inputs are
   `NaN` (imputed by the pipeline, as in training). pH and NPK are excluded from inference by default so
   predictions do not change when sensors are added or removed (`include_in_inference` in the contract).
   `null` NPK is never converted to zero.
5. **Version pinning.** The artifact was trained with scikit-learn **1.6.1**. Under 1.9.1 it *loads*
   but fails at inference. The loader refuses a different major.minor version (override:
   `AI_STRICT_SKLEARN_VERSION=0`, not recommended). Install with `pip install -r 03_ai_legacy/requirements.txt`.
6. **Security.** `joblib` executes pickled code. The artifact is loaded only if its SHA-256 equals the
   value in `feature_contract.json` and it lives inside `models/`. Retraining means updating that hash
   in the same commit, after reviewing the artifact.

## Re-running the evaluation

```bash
pip install -r 03_ai_legacy/requirements.txt
python 03_ai_legacy/src/evaluate_confidence.py
```

## Decisions needed from the team

- Do the firmware/sensors provide `Soil Humidity` and `Time`? If yes, add them to the telemetry
  contract (they are currently *forbidden* extra fields) and to the feature contract; then AUTO can run on real data.
- What are their units/semantics? Until known they stay marked `UNVERIFIED` and are reported by `GET /api/ai/status`.
- Re-validate the confidence threshold with supervised hardware measurements.
