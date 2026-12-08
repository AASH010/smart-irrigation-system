"""AUTO / MANUAL / Manual Assist behaviour and mode transitions."""

import pytest

from helpers import DEVICE, FakeClock, RecordingActuator, seed_profile, snapshot
from services import ai_recommendations, device_state, event_log, settings_service
from services import alert_service as A
from services import event_types as ET
from irrigation_ai import recommendation as R
from irrigation_ai.runtime import TimeToStart
from services.ai_service import AiPrediction, Assessment
from services.alert_service import AlertService
from services.decision_engine import DecisionEngine, EngineError
from services.mode_manager import ModeChangeRejected, ModeManager
from services.pump_controller import ControllerConfig, PumpController


def _tts(p30):
    return TimeToStart("OK", "", 18.0, 24.0, 30.0, False, {15: min(1.0, p30 / 2), 30: p30, 60: 1.0}, 24.0, "1.0.0")


class FakeAi:
    """Scripted AI: it only returns predictions + a recommendation, exactly like the real AiService (never a pump command)."""

    def __init__(self):
        self.status_value, self.p30 = "ok", 0.0
        self.calls, self.observed = 0, []

    def observe(self, snap):
        self.observed.append(snap.timestamp)

    def assess(self, snap, profile, *, pump_on, sensor_data_ok=True, ai_enabled=True, early_warning_enabled=True):
        self.calls += 1
        tts = _tts(self.p30) if (self.status_value == "ok" and ai_enabled) else None
        pred = AiPrediction("disabled" if not ai_enabled else self.status_value, None if tts else "scripted failure", tts)
        rec = R.recommend(sensor_data_ok=sensor_data_ok, pump_on=pump_on, start_reached=snap.moisture <= profile["moisture_start_pct"],
                          stop_reached=snap.moisture >= profile["moisture_stop_pct"], time_to_start=tts,
                          ai_problem=None if tts else self.status_value, ai_enabled=ai_enabled, early_warning_enabled=early_warning_enabled)
        return Assessment(pred, rec)

    def readiness(self):
        return self.status_value == "ok", []

    def soon(self):
        self.status_value, self.p30 = "ok", 0.9

    def quiet(self):
        self.status_value, self.p30 = "ok", 0.0

    def fail(self, status="unavailable"):
        self.status_value = status


class Env:
    def __init__(self):
        self.clock = FakeClock()
        self.actuator = RecordingActuator()
        self.controller = PumpController(self.actuator, clock=self.clock,
                                         config=ControllerConfig(ack_timeout_s=10, mismatch_grace_s=15))
        self.alerts = AlertService(self.clock)
        self.ai = FakeAi()
        self.engine = DecisionEngine(controller=self.controller, ai=self.ai, alerts=self.alerts, clock=self.clock)
        self.modes = ModeManager(controller=self.controller, ai=self.ai, alerts=self.alerts, clock=self.clock)

    def push(self, moisture, pump=False, advance=5):
        self.clock.advance(advance)
        self.engine.on_telemetry(snapshot(self.clock, moisture=moisture, pump=pump))

    def ack_last(self, reported=None):
        cmd = self.actuator.sent[-1]
        self.controller.handle_ack({"command_id": cmd["command_id"], "device_id": DEVICE, "result": "accepted",
                                    "reported_state": cmd["pump_state"] if reported is None else reported})

    def sent(self, source=None):
        return [p for p in self.actuator.sent if source is None or p["source"] == source]

    def open_alerts(self, alert_type):
        return self.alerts.list(status="open", alert_type=alert_type)


@pytest.fixture
def env():
    e = Env()
    seed_profile()
    return e


def use_mode(mode):
    settings_service.persist_mode(mode, actor="test")


# =================================================================== AUTO (rule-based)
def test_auto_starts_pump_at_the_actual_start_threshold_through_controller(env):
    use_mode("AUTO")
    env.push(30.0)
    assert [p["source"] for p in env.actuator.sent] == ["AUTO"] and env.actuator.sent[0]["pump_state"] is True
    rec = ai_recommendations.latest(DEVICE)
    assert rec["predicted_class"] == "WATERING_REQUIRED" and rec["decision_status"] == "accepted"
    assert rec["command_id"] == env.actuator.sent[0]["command_id"] and rec["mode"] == "AUTO" and rec["profile_version"] == 1


def test_auto_never_starts_on_a_prediction_alone(env):
    use_mode("AUTO")
    env.ai.soon()
    for moisture in (45.0, 42.0, 40.0):
        env.push(moisture)
    assert env.actuator.sent == []
    assert ai_recommendations.latest(DEVICE)["predicted_class"] == "WATERING_REQUIRED_SOON"


def test_auto_works_without_the_ai(env):
    use_mode("AUTO")
    env.ai.fail()
    env.push(30.0)
    assert len(env.sent("AUTO")) == 1                       # the rule-based start does not wait for the AI
    env.ack_last()
    env.push(40.0, pump=True)
    env.push(61.0, pump=True)                               # stop threshold is 60
    assert env.actuator.sent[-1]["pump_state"] is False and env.actuator.sent[-1]["source"] == "AUTO"
    assert len(env.open_alerts(A.AI_UNAVAILABLE)) == 1      # one notice, not one per reading


def test_auto_stops_at_the_actual_stop_threshold_only(env):
    use_mode("AUTO")
    env.push(30.0); env.ack_last()
    env.push(45.0, pump=True)
    assert len(env.sent("AUTO")) == 1
    env.push(60.0, pump=True)
    assert env.actuator.sent[-1]["pump_state"] is False and env.actuator.sent[-1]["source"] == "AUTO"


def test_auto_wet_soil_does_not_start(env):
    use_mode("AUTO")
    env.push(65.0)
    assert env.actuator.sent == []


def test_auto_controller_rejection_is_recorded_on_the_recommendation(env):
    use_mode("AUTO")
    settings_service.set_emergency_stop(True)
    env.push(30.0)
    rec = ai_recommendations.latest(DEVICE)
    assert rec["decision_status"] == "rejected" and rec["decision_reason"] == "controller_rejected:emergency_stop_active"


def test_auto_without_profile_makes_no_decisions():
    e = Env()
    use_mode("AUTO")
    e.push(10.0)
    assert e.actuator.sent == [] and e.ai.calls == 0


def test_stale_reading_pauses_decisions_with_notice(env):
    use_mode("AUTO")
    env.clock.advance(5)
    stale = snapshot(env.clock, moisture=10.0, ts=env.clock.now - 500)
    env.engine.on_telemetry(stale)
    assert env.actuator.sent == [] and env.ai.calls == 0
    assert len(env.open_alerts(A.SENSOR_STALE)) == 1


def test_duplicate_or_older_reading_is_ignored_by_control(env):
    use_mode("AUTO")
    env.push(30.0)
    calls = env.ai.calls
    env.engine.on_telemetry(snapshot(env.clock, moisture=30.0, ts=env.clock.now - 1))
    env.engine.on_telemetry(snapshot(env.clock, moisture=30.0))
    assert env.ai.calls == calls


# =================================================================== MANUAL
def test_manual_never_executes_any_recommendation(env):
    use_mode("MANUAL")
    env.ai.soon()
    for moisture in (30.0, 29.0, 28.0):
        env.push(moisture)
    assert env.actuator.sent == []
    assert ai_recommendations.latest(DEVICE)["decision_status"] == "advisory"


def test_manual_creates_one_watering_alert_with_deadline(env):
    use_mode("MANUAL")
    for moisture in (34.0, 33.0, 32.0):
        env.push(moisture)
    alerts = env.open_alerts(A.WATERING_REQUIRED)
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert["deadline_ts"] - alert["created_ts"] == 60 and alert["profile_version"] == 1
    assert alert["recommended_action"] == "pump_on" and "Turn the pump ON" in alert["message"]
    assert alert["threshold_pct"] == 35.0 and alert["moisture_pct"] == 34.0


def test_no_alert_above_start_threshold(env):
    use_mode("MANUAL")
    env.push(36.0)
    assert env.open_alerts(A.WATERING_REQUIRED) == []


def test_user_on_marks_alert_action_taken_then_resolved_when_pump_runs(env):
    use_mode("MANUAL")
    env.push(30.0)
    alert = env.open_alerts(A.WATERING_REQUIRED)[0]
    outcome = env.controller.request(True, "USER", device_id=DEVICE, requested_by="api")
    env.engine.note_user_command(outcome, DEVICE, "api")
    assert env.alerts.get(alert["alert_id"])["status"] == "action_taken"
    env.ack_last()
    env.push(40.0, pump=True)
    assert env.alerts.get(alert["alert_id"])["status"] == "resolved"
    assert env.alerts.get(alert["alert_id"])["resolution"] == "pump_started"


def test_stop_alert_when_threshold_reached_and_resolved_after_off(env):
    use_mode("MANUAL")
    env.push(30.0)
    on = env.controller.request(True, "USER", device_id=DEVICE); env.ack_last()
    env.push(61.0, pump=True)
    stop = env.open_alerts(A.STOP_WATERING)
    assert len(stop) == 1 and stop[0]["deadline_ts"] - stop[0]["created_ts"] == 30   # independent stop grace
    off = env.controller.request(False, "USER", device_id=DEVICE)
    env.engine.note_user_command(off, DEVICE)
    env.ack_last()
    env.push(62.0, pump=False)
    assert env.alerts.get(stop[0]["alert_id"])["status"] == "resolved"


def test_alert_stays_open_inside_hysteresis_band_and_clears_at_stop_threshold(env):
    use_mode("MANUAL")
    env.push(30.0)
    env.push(45.0)                                   # between start (35) and stop (60)
    assert len(env.open_alerts(A.WATERING_REQUIRED)) == 1
    env.push(61.0)
    assert env.open_alerts(A.WATERING_REQUIRED) == []


# =================================================================== Manual Assist
def test_assist_enabled_acts_after_deadline_and_is_labelled_as_assist(env):
    use_mode("MANUAL")
    settings_service.set_manual_assist(True)
    env.push(30.0)
    alert = env.open_alerts(A.WATERING_REQUIRED)[0]

    env.clock.advance(30); env.engine.tick()
    assert env.actuator.sent == []                    # grace period (60 s) not over yet
    env.push(29.0, advance=31)                        # keep telemetry fresh past the deadline
    env.engine.tick()

    sent = env.sent("MANUAL_ASSIST")
    assert len(sent) == 1 and sent[0]["pump_state"] is True
    done = env.alerts.get(alert["alert_id"])
    assert done["status"] == "action_taken" and done["resolution"] == "manual_assist"
    event = event_log.query_events(event_type=ET.MANUAL_ASSIST_ACTION)["events"][0]
    assert event["command_id"] == sent[0]["command_id"] and event["alert_id"] == alert["alert_id"]
    assert event["details"]["grace_s"] == 60 and event["details"]["elapsed_grace_s"] >= 60
    assert event["details"]["trigger"] == "alert_deadline" and event["details"]["ai_recommendation_id"]
    assert len(env.open_alerts(A.MANUAL_ASSIST_ACTED)) == 1
    command = env.controller.get_command(sent[0]["command_id"])
    assert command["source"] == "MANUAL_ASSIST" and command["alert_id"] == alert["alert_id"]


def test_assist_disabled_never_acts_but_keeps_escalating(env):
    use_mode("MANUAL")
    settings_service.set_manual_assist(False)
    env.push(30.0)
    first = env.open_alerts(A.WATERING_REQUIRED)[0]
    env.push(30.0, advance=61)
    env.engine.tick()
    assert env.actuator.sent == []
    assert env.alerts.get(first["alert_id"])["status"] == "expired"
    env.push(29.0)                                     # still dry -> re-armed, one level up
    again = env.open_alerts(A.WATERING_REQUIRED)
    assert len(again) == 1 and again[0]["escalation_level"] == 1


def test_user_response_before_deadline_prevents_assist(env):
    use_mode("MANUAL")
    settings_service.set_manual_assist(True)
    env.push(30.0)
    outcome = env.controller.request(True, "USER", device_id=DEVICE)
    env.engine.note_user_command(outcome, DEVICE)
    env.ack_last()
    env.push(31.0, pump=True, advance=70)
    env.engine.tick()
    assert env.sent("MANUAL_ASSIST") == []


def test_acknowledged_alert_is_not_overridden_by_assist(env):
    use_mode("MANUAL")
    settings_service.set_manual_assist(True)
    env.push(30.0)
    env.alerts.acknowledge(env.open_alerts(A.WATERING_REQUIRED)[0]["alert_id"], actor="me")
    env.push(30.0, advance=70)
    env.engine.tick()
    assert env.sent("MANUAL_ASSIST") == []


def test_assist_does_not_act_if_condition_cleared(env):
    use_mode("MANUAL")
    settings_service.set_manual_assist(True)
    env.push(30.0)
    alert = env.open_alerts(A.WATERING_REQUIRED)[0]
    env.push(50.0, advance=61)                          # soil recovered on its own (inside band: alert stays)
    env.engine.tick()
    assert env.sent("MANUAL_ASSIST") == []
    assert env.alerts.get(alert["alert_id"])["status"] == "resolved"


def test_assist_stop_after_stop_deadline(env):
    use_mode("MANUAL")
    settings_service.set_manual_assist(True)
    env.push(30.0)
    env.controller.request(True, "USER", device_id=DEVICE); env.ack_last()
    env.push(61.0, pump=True)
    env.push(62.0, pump=True, advance=31)               # stop grace is 30 s
    env.engine.tick()
    stop = env.sent("MANUAL_ASSIST")
    assert len(stop) == 1 and stop[0]["pump_state"] is False


def test_assist_respects_controller_safety_and_records_skip(env):
    use_mode("MANUAL")
    settings_service.set_manual_assist(True)
    env.push(30.0)
    settings_service.set_emergency_stop(True)
    env.push(30.0, advance=61)
    env.engine.tick()
    assert env.sent("MANUAL_ASSIST") == []
    skipped = event_log.query_events(event_type=ET.MANUAL_ASSIST_SKIPPED)["events"]
    assert len(skipped) == 1 and "emergency_stop_active" in skipped[0]["reason"]
    alert = env.alerts.list(alert_type=A.WATERING_REQUIRED)[0]
    assert alert["status"] == "expired" and alert["resolution"].startswith("assist_rejected")


def test_assist_disabled_does_not_disable_mandatory_safety(env):
    use_mode("MANUAL")
    settings_service.set_manual_assist(False)
    env.push(30.0)
    env.controller.request(True, "USER", device_id=DEVICE); env.ack_last()
    env.clock.advance(125); device_state.upsert(snapshot(env.clock, moisture=40.0, pump=True))
    env.engine.tick()
    assert env.actuator.sent[-1]["source"] == "SAFETY" and env.actuator.sent[-1]["pump_state"] is False


# =================================================================== recommendations
def test_user_accepts_recommendation_through_controller(env):
    use_mode("MANUAL")
    env.push(30.0)
    rec = ai_recommendations.latest(DEVICE)
    assert rec["predicted_class"] == "WATERING_REQUIRED"
    result = env.engine.respond_to_recommendation(rec["recommendation_id"], "accept", actor="me")
    assert result["command"]["accepted"] and env.sent("USER")
    stored = ai_recommendations.get(rec["recommendation_id"])
    assert stored["decision_status"] == "user_accepted" and stored["command_id"] == result["command"]["command_id"]
    with pytest.raises(EngineError) as again:
        env.engine.respond_to_recommendation(rec["recommendation_id"], "accept")
    assert again.value.code == "already_answered"


def test_user_rejects_recommendation_without_any_command(env):
    use_mode("MANUAL")
    env.push(30.0)
    rec = ai_recommendations.latest(DEVICE)
    env.engine.respond_to_recommendation(rec["recommendation_id"], "reject")
    assert env.actuator.sent == []
    assert ai_recommendations.get(rec["recommendation_id"])["decision_status"] == "user_rejected"


def test_stale_or_unusable_recommendations_cannot_be_accepted(env):
    use_mode("MANUAL")
    env.push(30.0)
    rec = ai_recommendations.latest(DEVICE)
    env.clock.advance(120)
    with pytest.raises(EngineError) as stale:
        env.engine.respond_to_recommendation(rec["recommendation_id"], "accept")
    assert stale.value.code == "recommendation_stale"
    env.ai.fail()
    env.push(50.0)
    bad = ai_recommendations.latest(DEVICE)
    assert bad["predicted_class"] == "INSUFFICIENT_DATA"
    with pytest.raises(EngineError) as unusable:
        env.engine.respond_to_recommendation(bad["recommendation_id"], "accept")
    assert unusable.value.code == "not_actionable"


# =================================================================== modes
def test_first_time_default_is_auto_and_not_silently_active_when_unready():
    e = Env()
    assert settings_service.get_mode() == {**settings_service.get_mode(), "mode": "AUTO", "is_default": True}
    ready, blockers = e.modes.auto_readiness()
    assert not ready and "plant_profile_missing" in blockers and "no_telemetry_received" in blockers


def test_switch_to_auto_is_refused_until_ready_and_logged(env):
    use_mode("MANUAL")
    env.ai.fail()                                       # an AI outage is never an AUTO blocker
    with pytest.raises(ModeChangeRejected) as exc:
        env.modes.switch("AUTO", actor="me")
    assert "no_telemetry_received" in exc.value.blockers and not any(b.startswith("ai:") for b in exc.value.blockers)
    assert settings_service.current_mode() == "MANUAL"
    assert event_log.count_events(ET.MODE_CHANGE_REJECTED) == 1


def test_switch_to_auto_succeeds_when_ready_and_cancels_manual_alerts(env):
    use_mode("MANUAL")
    env.push(30.0)
    assert len(env.open_alerts(A.WATERING_REQUIRED)) == 1
    result = env.modes.switch("AUTO", actor="me", reason="going away")
    assert result == {"mode": "AUTO", "previous": "MANUAL", "changed": True}
    assert env.open_alerts(A.WATERING_REQUIRED) == []
    change = event_log.query_events(event_type=ET.MODE_CHANGED)["events"][0]
    assert change["user_id"] == "me" and change["details"]["previous"] == "MANUAL"


def test_stale_telemetry_blocks_auto_switch(env):
    use_mode("MANUAL")
    env.push(30.0)
    env.clock.advance(200)
    with pytest.raises(ModeChangeRejected) as exc:
        env.modes.switch("AUTO")
    assert "telemetry_stale" in exc.value.blockers


def test_mode_switch_preserves_runtime_accounting(env):
    use_mode("MANUAL")
    env.push(30.0)
    env.controller.request(True, "USER", device_id=DEVICE); env.ack_last()
    env.clock.advance(50)
    env.push(31.0, pump=True)
    before = env.controller.status(DEVICE)["running_for_s"]
    env.modes.switch("AUTO", actor="me")
    after = env.controller.status(DEVICE)["running_for_s"]
    assert after >= before > 0
    change = event_log.query_events(event_type=ET.MODE_CHANGED)["events"][0]
    assert change["details"]["pump"]["running_for_s"] == before


def test_switch_manual_never_blocked_and_same_mode_is_noop(env):
    use_mode("AUTO")
    assert env.modes.switch("MANUAL")["changed"] is True
    assert env.modes.switch("MANUAL")["changed"] is False


def test_mode_and_assist_setting_survive_restart_simulation(env):
    settings_service.persist_mode("MANUAL", actor="me")
    settings_service.set_manual_assist(True, actor="me")
    from database import app_database
    app_database.reset_initialisation_cache()           # a "restart": nothing is cached in memory
    assert settings_service.current_mode() == "MANUAL" and settings_service.manual_assist_enabled() is True


# =================================================================== AI advice (plan 10.3: no repeated notices)
def test_soon_notice_and_recommendation_are_issued_once_per_cycle(env):
    use_mode("MANUAL")
    env.ai.soon()
    for moisture in (45.0, 44.0, 43.0, 42.0):
        env.push(moisture)
    soon = [r for r in ai_recommendations.list_recent(device_id=DEVICE) if r["predicted_class"] == "WATERING_REQUIRED_SOON"]
    assert len(soon) == 1 and soon[0]["decision_status"] == "advisory"
    assert len(env.open_alerts(A.WATERING_SOON)) == 1 and env.actuator.sent == []


def test_soon_notice_closes_when_the_actual_threshold_is_reached(env):
    use_mode("MANUAL")
    env.ai.soon()
    env.push(40.0)
    assert len(env.open_alerts(A.WATERING_SOON)) == 1
    env.push(35.0)
    assert env.open_alerts(A.WATERING_SOON) == [] and len(env.open_alerts(A.WATERING_REQUIRED)) == 1


def test_soon_notice_closes_when_no_longer_expected(env):
    use_mode("MANUAL")
    env.ai.soon()
    env.push(40.0)
    env.ai.quiet()
    env.push(45.0)
    assert env.open_alerts(A.WATERING_SOON) == []


def test_insufficient_data_is_stored_once_per_reason_and_no_action_is_never_stored(env):
    use_mode("MANUAL")
    env.push(50.0)
    env.push(50.0)
    assert ai_recommendations.list_recent(device_id=DEVICE) == []        # NO_ACTION is not stored
    env.ai.fail("insufficient_data")
    for _ in range(3):
        env.push(50.0)
    rows = ai_recommendations.list_recent(device_id=DEVICE)
    assert [r["predicted_class"] for r in rows] == ["INSUFFICIENT_DATA"]


def test_accepting_a_soon_recommendation_only_acknowledges(env):
    use_mode("MANUAL")
    env.ai.soon()
    env.push(40.0)
    rec = ai_recommendations.latest(DEVICE)
    result = env.engine.respond_to_recommendation(rec["recommendation_id"], "accept", actor="me")
    assert result["command"] is None and env.actuator.sent == []
    assert ai_recommendations.get(rec["recommendation_id"])["decision_status"] == "user_accepted"


def test_ai_view_exposes_latest_forecast_for_the_dashboard(env):
    use_mode("MANUAL")
    env.ai.soon()
    env.push(40.0)
    view = env.engine.ai_view(DEVICE)
    assert view["recommendation"]["type"] == "WATERING_REQUIRED_SOON" and view["recommendation"]["watering_need_probability"]["30"] == 0.9
    assert view["recommendation"]["prototype_notice"]


def test_every_accepted_reading_is_shown_to_the_ai_history(env):
    use_mode("MANUAL")
    env.push(50.0)
    env.push(49.0)
    assert len(env.ai.observed) == 2
