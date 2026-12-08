"""Backend AI service (plan change 001): verified loading, live features, graceful degradation, and "predicts only"."""

import json
import shutil
from pathlib import Path

import pytest

from helpers import DEVICE, snapshot
from services import device_state
from services.ai_service import AiService

REPO_MODELS = Path(__file__).resolve().parents[3] / "03_ai" / "models"
PROFILE = {"moisture_start_pct": 30.0, "moisture_stop_pct": 60.0}


class Clock:
    def __init__(self, now=1_780_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def reading(ts, moisture, pump=False, temperature=24.0):
    return device_state.TelemetrySnapshot(device_id=DEVICE, timestamp=int(ts), moisture=moisture, temperature=temperature, ph=6.8, ec=1200.0,
                                          nitrogen=None, phosphorus=None, potassium=None, pump_state=pump, received_ts=float(ts))


def drying(ai, minutes=20, start=60.0, rate=0.3, t0=1_780_000_000):
    last = None
    for k in range(minutes + 1):
        last = reading(t0 + 60 * k, round(start - rate * k, 2))
        ai.observe(last)
    return last


@pytest.fixture
def ai():
    return AiService(models_dir=REPO_MODELS, strict_version=True, clock=Clock())


def test_loads_both_verified_models_and_reports_status(ai):
    info = ai.status()
    assert info["available"] and info["ready_for_auto"] is True and info["blockers"] == []
    assert set(info["model_versions"]) == {"time_to_start", "moisture_forecast_no_irrigation"}
    assert len(info["model_hash"]) == 64 and "simulator" in info["data_source_note"]


def test_too_little_history_means_insufficient_data_not_a_guess(ai):
    snap = reading(1_780_000_000, 50.0)
    ai.observe(snap)
    result = ai.assess(snap, PROFILE, pump_on=False)
    assert result.prediction.status == "insufficient_data" and result.prediction.reason == "insufficient_history"
    assert result.recommendation.type == "INSUFFICIENT_DATA"


def test_steady_drying_gives_a_physically_sensible_prediction(ai):
    last = drying(ai, minutes=20, start=60.0, rate=0.3)            # now at 54.0 %, margin 24 points, 0.3 %/min
    result = ai.assess(last, PROFILE, pump_on=False)
    assert result.prediction.ok
    tts = result.prediction.time_to_start
    assert 60 <= tts.minutes_p50 <= 100 and tts.minutes_p10 <= tts.minutes_p50 <= tts.minutes_p90
    assert result.prediction.moisture_forecast.moisture_pct[60] < last.moisture
    assert result.recommendation.type == "NO_ACTION"               # the threshold is more than an hour away


def test_threshold_close_gives_a_watering_soon_recommendation(ai):
    last = drying(ai, minutes=90, start=60.0, rate=0.3)            # reaches 33 %: about 10 minutes from the threshold
    result = ai.assess(last, PROFILE, pump_on=False)
    assert result.recommendation.type == "WATERING_REQUIRED_SOON" and result.recommendation.is_actual_event is False
    assert result.recommendation.watering_need_probability[30] >= 0.6 and result.recommendation.forecast_notice


def test_actual_event_does_not_depend_on_the_prediction(ai):
    last = drying(ai, minutes=90, start=60.0, rate=0.3)
    at_threshold = reading(last.timestamp + 60, 29.5)
    ai.observe(at_threshold)
    rec = ai.assess(at_threshold, PROFILE, pump_on=False).recommendation
    assert rec.type == "WATERING_REQUIRED" and rec.is_actual_event is True


def test_pump_running_means_no_start_prediction(ai):
    last = drying(ai, minutes=20)
    on = reading(last.timestamp + 60, last.moisture, pump=True)
    ai.observe(on)
    result = ai.assess(on, PROFILE, pump_on=True)
    assert result.recommendation.type == "NO_ACTION" and result.prediction.moisture_forecast is None


def test_out_of_order_and_incomplete_readings_are_ignored(ai):
    drying(ai, minutes=5)
    ai.observe(reading(1_780_000_000, 99.0))                       # older than the newest
    ai.observe(device_state.TelemetrySnapshot(device_id=DEVICE, timestamp=1_780_000_900, moisture=None, temperature=20.0, ph=None, ec=None,
                                              nitrogen=None, phosphorus=None, potassium=None, pump_state=False, received_ts=1.0))
    assert len(ai._history[DEVICE]) == 6


def test_history_is_trimmed_but_pump_history_is_kept(ai):
    t0 = 1_780_000_000
    ai.observe(reading(t0, 50.0, pump=True))
    for k in range(1, 60):
        ai.observe(reading(t0 + 60 * k, 50.0 - 0.3 * k))
    assert len(ai._history[DEVICE]) <= 21                          # 20 minutes of readings
    assert ai._pump_history[DEVICE].last_on_ts == t0               # but the last watering is still known


def test_missing_models_degrade_never_raise(tmp_path):
    ai = AiService(models_dir=tmp_path / "nothing", strict_version=True, clock=Clock())
    snap = reading(1_780_000_000, 50.0)
    ai.observe(snap)
    result = ai.assess(snap, PROFILE, pump_on=False)
    assert result.prediction.status == "unavailable" and result.recommendation.type == "INSUFFICIENT_DATA"
    assert ai.status()["available"] is False and ai.readiness()[0] is False
    below = reading(1_780_000_060, 28.0)
    assert ai.assess(below, PROFILE, pump_on=False).recommendation.type == "WATERING_REQUIRED"      # rules still work


def test_tampered_model_is_refused(tmp_path):
    copy = tmp_path / "models"
    shutil.copytree(REPO_MODELS, copy)
    path = copy / "time_to_start" / "1.0.0" / "model.joblib"
    path.write_bytes(path.read_bytes() + b"x")
    ai = AiService(models_dir=copy, strict_version=True, clock=Clock())
    assert ai.ensure_loaded() is False and "sha" in ai.status()["last_error"].lower()


def test_scikit_learn_version_mismatch_is_refused_when_strict(tmp_path):
    copy = tmp_path / "models"
    shutil.copytree(REPO_MODELS, copy)
    contract_path = copy / "time_to_start" / "1.0.0" / "feature_contract.json"
    contract = json.loads(contract_path.read_text())
    contract["training_environment"]["scikit_learn"] = "0.0.1"
    contract_path.write_text(json.dumps(contract))
    assert AiService(models_dir=copy, strict_version=True, clock=Clock()).ensure_loaded() is False
    assert AiService(models_dir=copy, strict_version=False, clock=Clock()).ensure_loaded() is True


def test_failed_load_is_retried_after_the_cooldown(tmp_path):
    clock = Clock()
    ai = AiService(models_dir=tmp_path / "later", strict_version=True, clock=clock)
    assert ai.ensure_loaded() is False
    shutil.copytree(REPO_MODELS, tmp_path / "later", dirs_exist_ok=True)
    assert ai.ensure_loaded() is False                             # inside the cooldown
    clock.now += 31
    assert ai.ensure_loaded() is True


def test_ai_service_cannot_command_the_pump():
    source = (Path(__file__).resolve().parents[1] / "services" / "ai_service.py").read_text()
    for forbidden in ("mqtt", "actuator", "pump_controller", "publish_command", "controller.request"):
        assert forbidden not in source
