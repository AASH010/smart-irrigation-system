"""Control-plane API: pump, settings/mode, plant profile, alerts, AI, logs, lineage, health, auth."""

import dataclasses
import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.routes import health_routes as health
from helpers import DEVICE, FakeClock, TEST_PROFILE, feed, snapshot
from services import ai_recommendations, device_state, event_log, heartbeat, lineage, settings_service
from services import event_types as ET
from helpers_ai import FakeAi
from services.mqtt_bus import InMemoryBroker
from services.runtime import build_control_plane
from simulators.scenarios import get_scenario
from simulators.station_runner import StationRunner


class Api:
    def __init__(self, monkeypatch):
        self.clock = FakeClock()
        self.broker = InMemoryBroker()
        monkeypatch.setenv("MQTT_PUMP_TOPIC", "a/pump"); monkeypatch.setenv("MQTT_PUMP_ACK_TOPIC", "a/ack")
        self.ai = FakeAi()
        self.plane = build_control_plane(role="full", bus=self.broker.client("backend"), ai=self.ai,
                                         clock=self.clock, use_leases=False, tick_interval_s=3600)
        self.plane.start()
        sc = get_scenario("manual_no_response")
        self.runner = StationRunner(self.broker.client("sim"), sc, telemetry_topic="a/tel", pump_topic="a/pump",
                                    ack_topic="a/ack", clock=self.clock)
        self.runner.start()
        self.client = TestClient(create_app(self.plane))

    def telemetry(self, moisture=30.0, advance=5, pump=False):
        self.clock.advance(advance)
        self.plane.engine.on_telemetry(snapshot(self.clock, moisture=moisture, pump=pump))
        self.broker.wait_idle()

    def profile(self, **over):
        return self.client.put("/api/plant/profile", json={**TEST_PROFILE, **over})

    def close(self):
        self.plane.stop(); self.broker.close()


@pytest.fixture
def api(monkeypatch):
    rig = Api(monkeypatch)
    yield rig
    rig.close()


@pytest.fixture
def ready(api):
    assert api.profile().status_code == 200
    assert api.client.patch("/api/settings/mode", json={"mode": "MANUAL"}).status_code == 200
    api.telemetry(30.0)
    return api


# ===================================================================== auth
def test_open_when_no_token_configured(api):
    assert api.client.get("/api/pump/status").status_code == 200


def test_token_protects_control_endpoints_but_not_health(api, monkeypatch):
    monkeypatch.setenv("API_AUTH_TOKEN", "s3cret-token")
    assert api.client.get("/api/pump/status").status_code == 401
    assert api.client.post("/api/pump/commands", json={"desired_state": True}).status_code == 401
    assert api.client.get("/api/logs", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert api.client.get("/api/pump/status", headers={"Authorization": "Bearer s3cret-token"}).status_code == 200
    assert api.client.get("/api/pump/status", headers={"X-API-Key": "s3cret-token"}).status_code == 200
    assert api.client.get("/api/telemetry/latest").status_code == 200       # read-only telemetry stays open


def test_actor_comes_from_credentials_never_from_the_client(ready, monkeypatch):
    monkeypatch.setenv("API_AUTH_TOKEN", "tok")
    response = ready.client.post("/api/pump/commands", headers={"X-API-Key": "tok"},
                                 json={"desired_state": True, "reason": "x"})
    assert response.json()["command"]["requested_by"] == "api-token"
    spoof = ready.client.post("/api/pump/commands", headers={"X-API-Key": "tok"},
                              json={"desired_state": False, "requested_by": "admin"})
    assert spoof.status_code == 422                                          # unknown field refused


# ===================================================================== pump
def test_command_returns_202_published_then_confirmed_by_the_simulator(ready):
    ready.runner.publish_once(ready.clock.now); ready.broker.wait_idle()
    response = ready.client.post("/api/pump/commands", json={"desired_state": True, "reason": "test"})
    assert response.status_code == 202
    body = response.json()
    assert body["result"]["accepted"] is True and body["command"]["source"] == "USER"
    ready.broker.wait_idle()
    status = ready.client.get("/api/pump/status").json()
    assert status["commanded_state"] is True and status["reported_state"] is True
    assert status["is_confirmed"] is True and status["confirmation"] == "confirmed"
    assert status["mode"] == "MANUAL" and status["controller_status"] == "ok"
    assert ready.client.get(f"/api/pump/commands/{body['command']['command_id']}").json()["status"] == "confirmed"
    listing = ready.client.get("/api/pump/commands").json()
    assert listing["count"] == 1


def test_refusals_are_409_with_a_machine_readable_reason(ready):
    ready.client.patch("/api/settings/mode", json={"mode": "AUTO"})
    assert ready.client.patch("/api/settings/mode", json={"mode": "AUTO"}).status_code == 200
    response = ready.client.post("/api/pump/commands", json={"desired_state": True})
    assert response.status_code == 409
    assert response.json()["result"]["reason"] == "user_on_not_allowed_in_auto_mode"


def test_publish_failure_is_503_and_state_is_honest(ready):
    ready.plane.bus.fail_next_publishes(1)
    response = ready.client.post("/api/pump/commands", json={"desired_state": True})
    assert response.status_code == 503 and response.json()["result"]["status"] == "failed"
    status = ready.client.get("/api/pump/status").json()
    assert status["commanded_state"] is False and status["confirmation"] == "unknown"


def test_idempotency_key_prevents_a_second_command(ready):
    first = ready.client.post("/api/pump/commands", json={"desired_state": True, "idempotency_key": "k1"}).json()
    again = ready.client.post("/api/pump/commands", json={"desired_state": True, "idempotency_key": "k1"}).json()
    assert again["result"]["command_id"] == first["result"]["command_id"] and again["result"]["idempotent_replay"]
    assert len(ready.broker.messages_on("a/pump")) == 1


def test_clients_cannot_claim_internal_sources(ready):
    for source in ("AUTO", "MANUAL_ASSIST", "SAFETY"):
        assert ready.client.post("/api/pump/commands", json={"desired_state": True, "source": source}).status_code == 422


def test_unknown_command_is_404_and_bad_status_filter_is_422(api):
    assert api.client.get("/api/pump/commands/nope").status_code == 404
    assert api.client.get("/api/pump/commands", params={"status": "bogus"}).status_code == 422


def test_emergency_stop_endpoints(ready):
    ready.client.post("/api/pump/commands", json={"desired_state": True}); ready.broker.wait_idle()
    stop = ready.client.post("/api/pump/emergency-stop", json={"reason": "leak"})
    assert stop.status_code == 202 and stop.json()["emergency_stop_active"] is True
    ready.broker.wait_idle()
    assert ready.client.post("/api/pump/commands", json={"desired_state": True}).json()["result"]["reason"] == "emergency_stop_active"
    assert ready.client.get("/api/pump/status").json()["emergency_stop_active"] is True
    assert ready.client.post("/api/pump/emergency-stop/clear").json() == {"emergency_stop_active": False}


# ===================================================================== settings / mode / profile
def test_first_time_settings_default_to_auto_and_report_blockers(api):
    body = api.client.get("/api/settings").json()
    assert body["mode"] == "AUTO" and body["mode_is_default"] is True and body["manual_assist_enabled"] is False
    assert body["auto_ready"] is False and body["auto_active"] is False
    assert "plant_profile_missing" in body["auto_blockers"]


def test_switching_to_auto_is_refused_with_blockers_until_ready(api):
    api.profile()
    api.client.patch("/api/settings/mode", json={"mode": "MANUAL"})
    api.ai.fail()                                      # an AI outage never blocks AUTO (control is rule-based)
    response = api.client.patch("/api/settings/mode", json={"mode": "AUTO"})
    assert response.status_code == 409 and response.json()["code"] == "auto_not_ready"
    assert "no_telemetry_received" in response.json()["blockers"] and not any(b.startswith("ai:") for b in response.json()["blockers"])
    api.telemetry(50.0)
    ok = api.client.patch("/api/settings/mode", json={"mode": "AUTO"})
    assert ok.status_code == 200 and ok.json()["mode"] == "AUTO" and ok.json()["settings"]["auto_active"] is True


def test_manual_assist_and_threshold_are_persisted(api):
    response = api.client.patch("/api/settings", json={"manual_assist_enabled": True, "ai_early_warning_enabled": False})
    assert response.status_code == 200
    stored = api.client.get("/api/settings").json()
    assert stored["manual_assist_enabled"] is True and stored["ai"]["ai_early_warning_enabled"]["value"] is False
    assert api.client.patch("/api/settings", json={}).status_code == 422
    assert api.client.patch("/api/settings", json={"manual_assist_enabled": "yes"}).status_code == 422
    assert api.client.patch("/api/settings", json={"ai_enabled": "yes"}).status_code == 422
    assert api.client.patch("/api/settings/mode", json={"mode": "TURBO"}).status_code == 422


def test_plant_profile_validation_versioning_and_audit(api):
    assert api.client.get("/api/plant/profile").json()["profile"] is None
    bad = api.profile(moisture_start_pct=70.0, moisture_stop_pct=60.0, max_runtime_s=0)
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_profile"
    fields = {e["field"] for e in bad.json()["errors"]}
    assert {"moisture_stop_pct", "max_runtime_s"} <= fields
    assert api.client.get("/api/plant/profile").json()["profile"] is None            # nothing half-saved

    first = api.profile().json()
    second = api.profile(moisture_start_pct=32.0).json()
    assert first["saved_version"] == 1 and second["saved_version"] == 2
    assert second["profile"]["moisture_start_pct"] == 32.0
    history = api.client.get("/api/plant/profile/history").json()
    assert [v["version"] for v in history["versions"]] == [2, 1]
    change = event_log.query_events(event_type=ET.PROFILE_UPDATED)["events"][0]
    assert change["details"]["changed_fields"] == ["moisture_start_pct"]
    assert change["details"]["old"]["moisture_start_pct"] == 35.0 and change["details"]["new"]["moisture_start_pct"] == 32.0


# ===================================================================== alerts
def test_alert_list_acknowledge_and_answering_with_a_pump_command(ready):
    alerts = ready.client.get("/api/alerts", params={"status": "open"}).json()
    assert alerts["count"] == 1
    alert = alerts["alerts"][0]
    assert alert["type"] == "WATERING_REQUIRED" and alert["recommended_action"] == "pump_on"
    assert ready.client.get(f"/api/alerts/{alert['alert_id']}").json()["alert_id"] == alert["alert_id"]
    assert ready.client.get("/api/alerts/missing").status_code == 404

    wrong = ready.client.post(f"/api/alerts/{alert['alert_id']}/action", json={"action": "pump_off"})
    assert wrong.status_code == 422

    done = ready.client.post(f"/api/alerts/{alert['alert_id']}/action", json={"action": "pump_on"})
    assert done.status_code == 202 and done.json()["alert"]["status"] == "action_taken"
    assert done.json()["alert"]["command_id"] == done.json()["result"]["command_id"]
    assert ready.client.post(f"/api/alerts/{alert['alert_id']}/acknowledge").status_code == 409   # no longer active


def test_acknowledge_flow_and_status_filter(ready):
    alert = ready.client.get("/api/alerts").json()["alerts"][0]
    acked = ready.client.post(f"/api/alerts/{alert['alert_id']}/acknowledge").json()
    assert acked["status"] == "acknowledged"
    assert ready.client.get("/api/alerts", params={"status": "active"}).json()["count"] == 0
    assert ready.client.get("/api/alerts", params={"status": "open"}).json()["count"] == 1
    assert ready.client.get("/api/alerts", params={"status": "bogus"}).status_code == 422


# ===================================================================== AI
def test_ai_endpoints(ready):
    status = ready.client.get("/api/ai/status").json()
    assert status["ready_for_auto"] is True and status["unverified_inputs"] == ["Soil Humidity", "Time"]
    latest = ready.client.get("/api/ai/recommendation").json()["recommendation"]
    assert latest["predicted_class"] == "ON" and latest["decision_status"] == "advisory" and latest["mode"] == "MANUAL"
    assert ready.client.get("/api/ai/recommendations").json()["count"] >= 1

    accepted = ready.client.post(f"/api/ai/recommendations/{latest['recommendation_id']}/respond",
                                 json={"response": "accept"})
    assert accepted.status_code == 200 and accepted.json()["command"]["accepted"] is True
    again = ready.client.post(f"/api/ai/recommendations/{latest['recommendation_id']}/respond",
                              json={"response": "reject"})
    assert again.status_code == 409 and again.json()["code"] == "already_answered"
    assert ready.client.post("/api/ai/recommendations/none/respond", json={"response": "accept"}).status_code == 404


def test_ai_forecast_endpoint_exposes_predictions_and_notices(api):
    assert api.client.get("/api/ai/forecast").json()["forecast"] is None
    api.profile()
    api.client.patch("/api/settings/mode", json={"mode": "MANUAL"})
    api.ai.soon()
    api.telemetry(40.0)
    body = api.client.get("/api/ai/forecast").json()
    rec = body["forecast"]["recommendation"]
    assert rec["type"] == "WATERING_REQUIRED_SOON" and rec["watering_need_probability"]["30"] == 0.9
    assert body["notices"]["prototype"] and api.client.get("/api/ai/context").status_code == 404


# ===================================================================== logs / lineage / reprocessed
def test_unified_logs_filters_pagination_and_single_event(ready):
    ready.client.post("/api/pump/commands", json={"desired_state": True}); ready.broker.wait_idle()
    pump = ready.client.get("/api/logs", params={"category": "pump"}).json()
    assert pump["count"] >= 4 and all(e["category"] == "pump" for e in pump["events"])
    assert pump["audit_ok"] is True
    command_id = ready.client.get("/api/pump/status").json()["last_command"]["command_id"]
    chain = ready.client.get("/api/logs", params={"command_id": command_id}).json()["events"]
    assert {e["event_type"] for e in chain} >= {"PUMP_COMMAND_REQUESTED", "PUMP_COMMAND_CONFIRMED"}

    page1 = ready.client.get("/api/logs", params={"limit": 2}).json()
    assert page1["count"] == 2 and page1["next_cursor"]
    page2 = ready.client.get("/api/logs", params={"limit": 2, "cursor": page1["next_cursor"]}).json()
    assert {e["event_id"] for e in page1["events"]}.isdisjoint({e["event_id"] for e in page2["events"]})

    one = ready.client.get(f"/api/logs/{page1['events'][0]['event_id']}")
    assert one.status_code == 200 and one.json()["event_id"] == page1["events"][0]["event_id"]
    assert ready.client.get("/api/logs/unknown-id").status_code == 404
    future = datetime(2100, 1, 1, tzinfo=timezone.utc).isoformat()
    assert ready.client.get("/api/logs", params={"start_time": future}).json()["count"] == 0
    assert ready.client.get("/api/logs", params={"start_time": "2100-01-02T00:00:00+00:00",
                                                 "end_time": "2100-01-01T00:00:00+00:00"}).status_code == 422
    assert ready.client.get("/api/logs", params={"min_severity": "critical"}).json()["count"] == 0


def test_lineage_endpoints_expose_explicit_states(api):
    lid = lineage.begin(7, "t")
    lineage.transition(lid, "SAVED_TO_DATASET", device_id="d", primary_row_id=3, primary_database_file="f.db")
    lineage.transition(lineage.begin(8, "t"), "QUEUED_FOR_REPAIR")
    page = api.client.get("/api/logs/lineage").json()
    by_raw = {i["raw_record_id"]: i for i in page["items"]}
    assert by_raw[7]["in_main_dataset"] is True and by_raw[8]["in_main_dataset"] is False
    assert "Do not infer dataset membership" in page["note"]
    assert api.client.get("/api/logs/lineage", params={"pending_only": "true"}).json()["count"] == 1
    assert api.client.get("/api/logs/lineage", params={"raw_record_id": 7}).json()["count"] == 1
    assert api.client.get("/api/logs/lineage", params={"state": "BOGUS"}).status_code == 422
    summary = api.client.get("/api/logs/lineage/summary").json()
    assert summary["total"] == 2 and summary["in_main_dataset"] == 1 and summary["pending"] == 1


def test_reprocessed_endpoint_is_validated_and_labelled_as_partial(api, tmp_path):
    directory = tmp_path / "reprocessed"
    directory.mkdir(parents=True, exist_ok=True)
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = [
        {"processed_at": "t1", "source_id": "s1", "source_file": "invalid_x.jsonl", "source_line": 1,
         "status": "saved", "reason": "ok", "device_id": "d", "timestamp": 5},
        {"processed_at": "t2", "status": "recovered", "raw_payload": {"a": 1}, "reason": None, "attempts": 2},
    ]
    (directory / f"reprocessed_{day}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\nNOT JSON\n")
    (directory / "other.txt").write_text("ignored")
    body = api.client.get("/api/logs/reprocessed").json()
    assert body["count"] == 2 and body["unreadable_lines"] == 1
    assert {i["origin"] for i in body["items"]} == {"invalid_processor", "failed_recovery"}
    assert "not the complete dataset" in body["note"]
    assert api.client.get("/api/logs/reprocessed", params={"status": "recovered"}).json()["count"] == 1
    assert api.client.get("/api/logs/reprocessed", params={"day": "../../etc"}).status_code in (404, 422)


# ===================================================================== health
def patch_core_checks(monkeypatch):
    async def ok():
        return {"connection": "ok", "registered": 0, "online": 0, "offline": 0}
    for name in ("_check_database", "_check_mqtt_broker", "_check_devices"):
        monkeypatch.setattr(health, name, ok)


def test_health_reports_components_without_breaking_the_core_contract(api, monkeypatch):
    patch_core_checks(monkeypatch)
    body = api.client.get("/api/health/").json()
    assert set(body["services"]) == {"database", "mqtt_broker", "devices"}
    assert set(body["components"]) == {"raw_database", "subscriber", "invalid_processor", "failed_recovery",
                                       "pump_controller", "actuator", "ai", "event_log", "alert_scheduler"}
    assert body["components"]["subscriber"]["status"] == "unknown"               # never ran: informational
    assert body["status"] == "healthy"


def test_stopped_control_watchdog_degrades_health_when_the_runtime_is_enabled(api, monkeypatch):
    patch_core_checks(monkeypatch)
    heartbeat.beat("pump_controller", "up", {"bus_connected": True}, now=1.0)       # ancient heartbeat
    body = api.client.get("/api/health/").json()
    assert body["components"]["pump_controller"]["status"] == "down"
    assert body["status"] == "degraded"


def test_components_are_informational_when_runtime_is_disabled(monkeypatch):
    patch_core_checks(monkeypatch)
    heartbeat.beat("pump_controller", "up", now=1.0)
    client = TestClient(create_app(build_control_plane(role="disabled")))
    body = client.get("/api/health/").json()
    assert body["components"]["pump_controller"]["status"] == "down" and body["status"] == "healthy"


def test_audit_failures_and_failed_actuator_are_visible(api, monkeypatch):
    patch_core_checks(monkeypatch)
    event_log._note_failure(RuntimeError("disk full"))
    body = api.client.get("/api/health/").json()
    assert body["components"]["event_log"]["status"] == "degraded"


def test_early_warning_switch_is_disabled_while_the_ai_is_off(api):
    off = api.client.patch("/api/settings", json={"ai_enabled": False})
    assert off.status_code == 200
    ai = api.client.get("/api/settings").json()["ai"]
    assert ai["ai_early_warning_enabled"]["editable"] is False and ai["ai_early_warning_enabled"]["active"] is False
    assert ai["ai_early_warning_enabled"]["disabled_reason"] == "Turn on AI to change this setting."
    blocked = api.client.patch("/api/settings", json={"ai_early_warning_enabled": False})
    assert blocked.status_code == 409 and blocked.json()["code"] == "setting_disabled_by_dependency"
    assert blocked.json()["depends_on"] == "ai_enabled"
    both = api.client.patch("/api/settings", json={"ai_enabled": True, "ai_early_warning_enabled": False})   # master first, then child
    assert both.status_code == 200 and both.json()["settings"]["ai"]["ai_early_warning_enabled"]["value"] is False
    assert api.client.get("/api/ai/status").json()["settings"]["ai_enabled"]["value"] is True
