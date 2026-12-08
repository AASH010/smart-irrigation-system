# AI Hybrid Rebuild: execution log

| Stage | Name | Status | Document |
|---:|---|---|---|
| 01 | Build AI Dataset Simulator | done | `ai_dataset_simulator/README.md` |
| 02 | Plant Profile Audit | done | `STAGE_02_PLANT_PROFILE_AUDIT.md`, `plant_profile_contract.json` |
| 03 | Telemetry Audit | done (live broker leg pending) | `STAGE_03_TELEMETRY_AUDIT.md` |
| 04 | Experiment Matrix | matrix 2.0 ready, **final size awaiting decision** | `STAGE_04_EXPERIMENT_MATRIX.md` |
| 04b | Size / interval / noise study | done, see addendum | `STAGE_04_SIZE_AND_INTERVAL_STUDY.md` |
| 05 | Dataset Preparation | pipeline done, **final dataset awaiting size decision** | `STAGE_05_DATASET_PREPARATION.md` |
| 06 | Model training | done: `soil_moisture_forecaster-1.0.0` | `STAGE_06_MODEL_TRAINING.md`, `03_ai/` |
| 07 | Model evaluation | done: forecaster accepted; threshold timing failed and led to plan change 001 (resolved) | `STAGE_07_MODEL_EVALUATION.md`, `03_ai/reports/stage07/` |
| change 001 | AI tasks redefined (time-to-start primary, no-irrigation forecast, derived watering need) | implemented | `PLAN_CHANGE_001_AI_TASKS.md` |
| 05b-07b | data, training, evaluation of the new tasks | done; accepted as simulator-validated prototype | `STAGE_06B_07B_NEW_TASK_MODELS.md`, `03_ai/reports/stage07b/` |
| 08 | recommendation engine | done | `STAGE_08_RECOMMENDATION_ENGINE.md` |
| 09 | backend integration | done; API/end-to-end test files not run in the build sandbox | `STAGE_09_BACKEND_INTEGRATION.md` |
| 10 | end-to-end validation | yours: run the full suite and check the Dashboard | |

AI settings and notifications (two on/off switches, dependent-setting rule): `../AI_SETTINGS_AND_NOTIFICATIONS.md`.
