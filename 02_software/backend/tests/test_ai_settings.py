"""AI settings (plan change 001): exactly two on/off switches; the early-warning switch depends on the master switch."""

import pytest

from helpers import DEVICE
from services import ai_recommendations, settings_service as ss
from services import alert_service as A
from test_decision_engine import Env, env, use_mode  # noqa: F401  (env is the fixture)


def test_defaults_and_only_boolean_values_are_accepted():
    assert ss.ai_enabled() is True and ss.ai_early_warning_active() is True
    for bad in ("yes", 1, 0, None, "true"):
        with pytest.raises(ss.SettingsError):
            ss.set_ai_enabled(bad, actor="t")
        with pytest.raises(ss.SettingsError):
            ss.set_ai_early_warning_enabled(bad, actor="t")


def test_child_cannot_be_changed_while_the_ai_is_off_and_its_value_is_remembered():
    ss.set_ai_early_warning_enabled(False, actor="t")
    ss.set_ai_enabled(False, actor="t")
    with pytest.raises(ss.SettingsDependencyError) as exc:
        ss.set_ai_early_warning_enabled(True, actor="t")
    assert exc.value.depends_on == "ai_enabled"
    assert ss.ai_early_warning_stored() is False          # nothing changed
    ss.set_ai_enabled(True, actor="t")
    assert ss.ai_early_warning_stored() is False and ss.ai_early_warning_active() is False   # the remembered choice is restored
    ss.set_ai_early_warning_enabled(True, actor="t")
    assert ss.ai_early_warning_active() is True


def test_turning_the_ai_off_does_not_overwrite_the_remembered_child_value():
    ss.set_ai_early_warning_enabled(True, actor="t")
    ss.set_ai_enabled(False, actor="t")
    view = ss.ai_settings_view()
    assert view["ai_enabled"] == {"value": False, "editable": True}
    child = view["ai_early_warning_enabled"]
    assert child["value"] is True and child["active"] is False and child["editable"] is False
    assert child["disabled_reason"] == ss.AI_EARLY_WARNING_DISABLED_REASON and child["depends_on"] == "ai_enabled"
    ss.set_ai_enabled(True, actor="t")
    child = ss.ai_settings_view()["ai_early_warning_enabled"]
    assert child["editable"] is True and child["disabled_reason"] is None and child["active"] is True


def test_a_corrupt_stored_value_falls_back_to_the_default():
    ss.set_setting(ss.KEY_AI_ENABLED, "maybe", actor="t")
    assert ss.ai_enabled() is True


def test_removed_settings_are_gone():
    for name in ("ai_confidence_threshold", "set_ai_confidence_threshold", "ai_forecast_horizon_minutes",
                 "set_ai_forecast_horizon_minutes", "ai_context_features", "set_ai_context_features"):
        assert not hasattr(ss, name), name
    snapshot = ss.settings_snapshot()
    assert "ai_confidence_threshold" not in snapshot and set(snapshot["ai"]) == {"ai_enabled", "ai_early_warning_enabled"}


def test_changes_are_audited():
    ss.set_ai_enabled(False, actor="me")
    from database.app_database import get_app_connection
    conn = get_app_connection()
    try:
        row = conn.execute("SELECT details_json FROM system_events WHERE event_type = 'SETTING_CHANGED' ORDER BY seq DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    assert '"ai_enabled"' in row["details_json"]


# ---------------------------------------------------------------- behaviour of the two switches in the engine
def test_ai_off_stops_the_early_warning_but_the_actual_notices_still_work_in_manual(env):
    use_mode("MANUAL")
    env.ai.soon()
    ss.set_ai_enabled(False, actor="t")
    env.push(40.0)
    assert env.open_alerts(A.WATERING_SOON) == [] and ai_recommendations.list_recent(device_id=DEVICE) == []
    env.push(34.0)                                                   # below the start threshold (35): the Backend notice
    assert len(env.open_alerts(A.WATERING_REQUIRED)) == 1 and env.actuator.sent == []
    assert env.engine.ai_view(DEVICE)["ai_status"] == "disabled"


def test_ai_off_does_not_stop_rule_based_auto(env):
    use_mode("AUTO")
    ss.set_ai_enabled(False, actor="t")
    env.push(30.0)
    assert len(env.sent("AUTO")) == 1


def test_early_warning_off_keeps_predictions_but_sends_no_early_warning(env):
    use_mode("MANUAL")
    env.ai.soon()
    ss.set_ai_early_warning_enabled(False, actor="t")
    env.push(40.0)
    assert env.open_alerts(A.WATERING_SOON) == []
    view = env.engine.ai_view(DEVICE)
    assert view["recommendation"]["type"] == "NO_ACTION" and view["recommendation"]["reason_code"] == "early_warning_disabled"
    assert view["recommendation"]["watering_need_probability"]["30"] == 0.9      # the forecast is still available
    env.push(34.0)
    assert len(env.open_alerts(A.WATERING_REQUIRED)) == 1


def test_switching_the_early_warning_off_closes_an_open_early_warning(env):
    use_mode("MANUAL")
    env.ai.soon()
    env.push(40.0)
    assert len(env.open_alerts(A.WATERING_SOON)) == 1
    ss.set_ai_early_warning_enabled(False, actor="t")
    env.push(39.0)
    assert env.open_alerts(A.WATERING_SOON) == []


def test_ai_off_clears_an_ai_unavailable_notice(env):
    use_mode("MANUAL")
    env.ai.fail()
    env.push(50.0)
    assert len(env.open_alerts(A.AI_UNAVAILABLE)) == 1
    ss.set_ai_enabled(False, actor="t")
    env.push(50.0)
    assert env.open_alerts(A.AI_UNAVAILABLE) == []
