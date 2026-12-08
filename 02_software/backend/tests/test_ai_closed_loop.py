"""Plan change 001, closed loop with the REAL models: the AI warns ahead, the Backend rules act at the actual thresholds."""

from helpers import DEVICE
from helpers_ai import REPO_MODELS
from services import ai_recommendations, settings_service
from services import alert_service as A
from services.ai_service import AiService
from test_decision_engine import Env, seed_profile, use_mode


def run_cycle(mode, steps=700):
    env = Env()
    seed_profile(max_runtime_s=3600, daily_cap_s=7200)
    use_mode(mode)
    env.ai = env.engine.ai = AiService(models_dir=REPO_MODELS, strict_version=True, clock=env.clock)
    profile = settings_service.get_active_profile()
    start, stop = profile["moisture_start_pct"], profile["moisture_stop_pct"]
    moisture, pump_on, log = 60.0, False, []
    sent_before = 0
    for step in range(steps):
        env.push(round(moisture, 2), pump=pump_on, advance=60)
        soon = bool(env.open_alerts(A.WATERING_SOON))
        if len(env.actuator.sent) > sent_before:
            sent_before = len(env.actuator.sent)
            pump_on = env.actuator.sent[-1]["pump_state"]
            env.ack_last()
            log.append((step, "ON" if pump_on else "OFF", round(moisture, 2)))
        if soon and not any(e[0] == "SOON" for e in log):
            log.append(("SOON", step, round(moisture, 2)))
        moisture = min(100.0, moisture + 0.8) if pump_on else moisture - 0.3
        if any(e[1] == "OFF" for e in log if e[0] != "SOON"):
            break
    return env, log, start, stop


def test_auto_cycle_warns_early_and_acts_only_at_the_actual_thresholds():
    env, log, start, stop = run_cycle("AUTO")
    soon = next(e for e in log if e[0] == "SOON")
    on = next(e for e in log if e[1] == "ON")
    off = next(e for e in log if e[1] == "OFF")
    assert soon[1] <= on[0] - 8, f"expected an early warning, got {log}"          # at least 8 minutes of notice
    assert on[2] <= start and off[2] >= stop                                       # rule-based: only at the actual thresholds
    assert all(p["source"] == "AUTO" for p in env.actuator.sent) and len(env.actuator.sent) == 2
    rows = ai_recommendations.list_recent(device_id=DEVICE)
    kinds = [r["predicted_class"] for r in rows]
    assert kinds.count("WATERING_REQUIRED_SOON") == 1 and kinds.count("WATERING_REQUIRED") == 1 and kinds.count("STOP_WATERING") == 1


def test_manual_cycle_never_commands_the_pump():
    env = Env()
    seed_profile(max_runtime_s=3600, daily_cap_s=7200)
    use_mode("MANUAL")
    env.ai = env.engine.ai = AiService(models_dir=REPO_MODELS, strict_version=True, clock=env.clock)
    moisture = 60.0
    for _ in range(140):
        env.push(round(moisture, 2), advance=60)
        moisture -= 0.3
    assert env.actuator.sent == []
    assert len(env.open_alerts(A.WATERING_REQUIRED)) == 1 and env.open_alerts(A.WATERING_SOON) == []
    view = env.engine.ai_view(DEVICE)
    assert view["recommendation"]["is_actual_event"] is True and view["recommendation"]["prototype_notice"]
