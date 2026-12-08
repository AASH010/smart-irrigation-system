"""AUTO, MANUAL and Manual Assist orchestration.

The engine never talks to MQTT. Every pump change is a request to the
PumpController, which owns validation and safety.

AUTO     RULE-BASED. The Backend detects the ACTUAL start/stop threshold from the
         sensor reading and asks the controller to start/stop the pump (the
         controller applies every safety rule). The AI plays no part in it.
MANUAL   The user is alerted at the ACTUAL start/stop thresholds and acts through
         the pump API (or accepts a recommendation). Nothing is executed on its
         own. With Manual Assist enabled, an alert the user ignored until its
         grace period ends may trigger a bounded intervention (``MANUAL_ASSIST``).
AI       In both modes the AI only predicts (time to the start threshold, watering
         need probability, no-irrigation moisture forecast) and the recommendation
         layer turns that into advisory notices (WATERING_REQUIRED_SOON ...).
Always   Mandatory safety (max runtime, stale sensor, mismatch, emergency
         stop) lives in the controller and cannot be disabled here.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

from services import ai_recommendations, device_state, event_log, heartbeat
from services import alert_service as A
from services import event_types as ET
from services import settings_service
from services.device_state import TelemetrySnapshot

logger = logging.getLogger(__name__)

COMPONENT = "decision_engine"


class EngineError(Exception):
    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


class DecisionEngine:
    def __init__(self, *, controller, ai, alerts: A.AlertService,
                 clock: Callable[[], float] = time.time) -> None:
        self.controller = controller
        self.ai = ai
        self.alerts = alerts
        self._clock = clock
        self._ai_view: dict[str, dict[str, Any]] = {}
        self._last_insufficient: dict[str, str] = {}

    # ------------------------------------------------------------------ entry points
    def on_telemetry(self, snapshot: TelemetrySnapshot) -> None:
        """Called after a VALID reading was stored. Never raises."""
        try:
            self._on_telemetry(snapshot)
        except Exception as exc:  # noqa: BLE001 - control errors must not break ingestion
            logger.exception("Decision engine failed")
            event_log.record_event(ET.WORKER_FAILED, severity="error", source_component=COMPONENT,
                                   device_id=snapshot.device_id, reason=f"{type(exc).__name__}: {exc}")

    def _on_telemetry(self, snapshot: TelemetrySnapshot) -> None:
        now = self._clock()

        if not device_state.upsert(snapshot):
            return  # older or duplicate reading: ignore for control purposes

        self.controller.handle_telemetry(snapshot, now)
        heartbeat.beat(COMPONENT, "up", {"last_device": snapshot.device_id})  # wall clock: liveness
        self.ai.observe(snapshot)

        profile = settings_service.get_active_profile()
        if profile is None:
            self._notice(A.AI_UNAVAILABLE, snapshot.device_id,
                         "No plant profile is configured, so no irrigation decisions are made.", None)
            return

        fresh = device_state.freshness(snapshot, profile["sensor_freshness_s"], now)
        if fresh["status"] != "fresh" or not device_state.moisture_usable(snapshot):
            self._notice(A.SENSOR_STALE, snapshot.device_id,
                         f"Sensor data is {fresh['status']}; irrigation decisions are paused.", profile)
            return
        self.alerts.resolve_open(snapshot.device_id, A.SENSOR_STALE, "telemetry_fresh_again")

        mode = settings_service.current_mode()
        rec = self._assess(snapshot, mode, profile)

        if mode == "AUTO":
            self._auto(snapshot, profile, rec)
        else:
            self._manual(snapshot, profile, rec)

    def tick(self, now: float | None = None) -> None:
        """Periodic work independent of telemetry: watchdog + alert deadlines."""
        now = now if now is not None else self._clock()
        try:
            self.controller.tick(now)
            self._process_deadlines(now)
            heartbeat.beat("alert_scheduler", "up")  # wall clock: liveness
        except Exception as exc:  # noqa: BLE001
            logger.exception("Control tick failed")
            event_log.record_event(ET.WORKER_FAILED, severity="error", source_component=COMPONENT,
                                   reason=f"tick: {type(exc).__name__}: {exc}")

    # ------------------------------------------------------------------ AI (advisory in both modes)
    def _pump_on(self, device_id: str) -> bool:
        status = self.controller.status(device_id)
        return bool(status["commanded_state"]) or status["reported_state"] is True

    def _assess(self, snapshot, mode, profile) -> dict[str, Any]:
        """One AI assessment per accepted reading: predictions, the recommendation, and (de-duplicated) persistence."""
        device = snapshot.device_id
        pump_on = self._pump_on(device)
        try:
            assessment = self.ai.assess(snapshot, profile, pump_on=pump_on, sensor_data_ok=True,
                                        ai_enabled=settings_service.ai_enabled(),
                                        early_warning_enabled=settings_service.ai_early_warning_active())
        except Exception as exc:  # noqa: BLE001 - the AI can never break the control path
            logger.exception("AI assessment failed")
            from services.ai_service import AiPrediction, Assessment, R
            assessment = Assessment(AiPrediction("error", f"{type(exc).__name__}: {exc}"[:300]),
                                    R.recommend(sensor_data_ok=True, pump_on=pump_on,
                                                start_reached=snapshot.moisture <= profile["moisture_start_pct"],
                                                stop_reached=snapshot.moisture >= profile["moisture_stop_pct"],
                                                time_to_start=None, ai_problem="ai_error"))
        rec = assessment.recommendation
        cycle = self.controller.cycle_key(device)
        rec_id = self._persist(snapshot, mode, profile, assessment, cycle)
        self._view_update(snapshot, assessment, rec_id, cycle)

        pred = assessment.prediction
        if pred.status in ("unavailable", "error"):
            self._notice(A.AI_UNAVAILABLE, device,
                         f"AI predictions are {pred.status}: {pred.reason}. Rule-based control continues.", profile)
        else:
            self.alerts.resolve_open(device, A.AI_UNAVAILABLE, "ai_recovered")

        if rec.type == "WATERING_REQUIRED_SOON":
            self.alerts.create(
                A.WATERING_SOON, device, cycle_key=cycle, profile=profile, moisture=snapshot.moisture,
                threshold=profile["moisture_start_pct"], severity="info", recommendation_id=rec_id, message=rec.reason)
        else:
            reason = "start_threshold_reached" if rec.type == "WATERING_REQUIRED" else \
                     "disabled_by_user" if rec.reason_code in ("ai_disabled", "early_warning_disabled") else \
                     "pump_started" if pump_on else "no_longer_expected"
            self.alerts.resolve_open(device, A.WATERING_SOON, reason)
        return {"id": rec_id, "assessment": assessment, "recommendation": rec, "pump_on": pump_on, "cycle": cycle}

    def _persist(self, snapshot, mode, profile, assessment, cycle) -> str | None:
        """Plan 10.3: one stored recommendation per (type, watering cycle); NO_ACTION is never stored; INSUFFICIENT_DATA only on change."""
        rec, device = assessment.recommendation, snapshot.device_id
        if rec.type == "NO_ACTION":
            self._last_insufficient.pop(device, None)
            return None
        if rec.type == "INSUFFICIENT_DATA":
            if self._last_insufficient.get(device) == rec.reason_code:
                return None
            self._last_insufficient[device] = rec.reason_code
        else:
            self._last_insufficient.pop(device, None)
            existing = ai_recommendations.find_in_cycle(device, rec.type, cycle)
            if existing is not None:
                return existing["recommendation_id"]
        features = assessment.prediction.features
        return ai_recommendations.create(
            device_id=device, recommendation=rec.to_dict(), ai_status="ok" if rec.reliability == "OK" else "insufficient_data",
            telemetry_timestamp=snapshot.timestamp, mode=mode, profile=profile, cycle_key=cycle, features=features, now=self._clock())

    def _view_update(self, snapshot, assessment, rec_id, cycle) -> None:
        pred, rec = assessment.prediction, assessment.recommendation
        self._ai_view[snapshot.device_id] = {
            "device_id": snapshot.device_id, "telemetry_timestamp": snapshot.timestamp, "updated_at": event_log.utc_iso(self._clock()),
            "ai_status": pred.status, "ai_reason": pred.reason, "recommendation_id": rec_id, "cycle_key": cycle,
            "recommendation": rec.to_dict(), "warnings": list(pred.warnings),
        }

    def ai_view(self, device_id: str | None = None) -> dict[str, Any] | None:
        """Latest prediction + recommendation per device (for the Dashboard); kept in memory, refreshed with every reading."""
        device = device_id or device_state.default_device()
        return self._ai_view.get(device) if device else None

    # ------------------------------------------------------------------ AUTO (rule-based)
    def _auto(self, snapshot, profile, ctx) -> None:
        """The Backend detects the ACTUAL threshold events from the reading; the controller applies every safety rule."""
        device, rec_id, pump_on = snapshot.device_id, ctx["id"], ctx["pump_on"]
        moisture = snapshot.moisture
        if not pump_on and moisture <= profile["moisture_start_pct"]:
            self._execute(True, rec_id, device, "start_threshold_reached")
        elif pump_on and moisture >= profile["moisture_stop_pct"]:
            self._execute(False, rec_id, device, "stop_threshold_reached")
        elif rec_id and ctx["recommendation"].is_actual_event:
            ai_recommendations.set_decision(rec_id, "no_action", "pump_already_in_requested_state")

    def _execute(self, desired: bool, rec_id: str | None, device: str, reason: str) -> None:
        outcome = self.controller.request(desired, "AUTO", device_id=device, reason=reason,
                                          recommendation_id=rec_id, correlation_id=rec_id)
        if rec_id is None:
            return
        if outcome.accepted:
            ai_recommendations.set_decision(rec_id, "accepted", reason, command_id=outcome.command_id)
        else:
            ai_recommendations.set_decision(rec_id, "rejected", f"controller_rejected:{outcome.reason}",
                                            command_id=outcome.command_id)

    # ------------------------------------------------------------------ MANUAL
    def _manual(self, snapshot, profile, ctx) -> None:
        """Nothing is executed. The user is alerted at the ACTUAL thresholds (detected from the reading, not predicted)."""
        device, rec_id, pump_on, cycle = snapshot.device_id, ctx["id"], ctx["pump_on"], ctx["cycle"]
        rec = ctx["recommendation"]
        if rec_id is not None and rec.is_actual_event:
            ai_recommendations.set_decision(rec_id, "advisory", "manual_mode_user_decides")
        start, stop = profile["moisture_start_pct"], profile["moisture_stop_pct"]
        moisture = snapshot.moisture
        ai_hint = ""

        # Watering required: below the start threshold, pump not running.
        if not pump_on and moisture <= start:
            self.alerts.create(
                A.WATERING_REQUIRED, device, cycle_key=cycle, profile=profile, moisture=moisture, threshold=start,
                deadline_s=profile["manual_assist_start_grace_s"], severity="warning",
                recommendation_id=rec_id if rec.type == "WATERING_REQUIRED" else None,
                message=f"Soil moisture {moisture:g}% is at or below the start threshold {start:g}%. "
                        f"Turn the pump ON.{ai_hint}",
            )
        else:
            # Hysteresis: the alert stays open until watering started or the stop threshold was reached.
            for alert in self.alerts.open_for(device, A.WATERING_REQUIRED):
                if pump_on:
                    self.alerts.resolve(alert["alert_id"], "pump_started")
                elif moisture >= stop:
                    self.alerts.resolve(alert["alert_id"], "condition_cleared",
                                        {"moisture_pct": moisture})

        # Stop watering: pump running and the stop threshold reached.
        if pump_on and moisture >= stop:
            self.alerts.create(
                A.STOP_WATERING, device, cycle_key=cycle, profile=profile, moisture=moisture, threshold=stop,
                deadline_s=profile["manual_assist_stop_grace_s"], severity="warning",
                recommendation_id=rec_id if rec.type == "STOP_WATERING" else None,
                message=f"Soil moisture {moisture:g}% reached the stop threshold {stop:g}%. "
                        f"Turn the pump OFF.{ai_hint}",
            )
        elif not pump_on:
            for alert in self.alerts.open_for(device, A.STOP_WATERING):
                self.alerts.resolve(alert["alert_id"], "pump_stopped")

    # ------------------------------------------------------------------ deadlines / Manual Assist
    def _process_deadlines(self, now: float) -> None:
        for alert in self.alerts.due(now):
            if alert["type"] not in A.ACTION_TYPES:
                self.alerts.expire(alert["alert_id"], "deadline_passed")
                continue
            self._on_deadline(alert, now)

    def _on_deadline(self, alert: dict[str, Any], now: float) -> None:
        alert_id = alert["alert_id"]
        mode = settings_service.current_mode()
        assist = settings_service.manual_assist_enabled()

        if mode != "MANUAL":
            self.alerts.cancel(alert_id, "mode_not_manual")
            return

        if alert["status"] == A.ACKNOWLEDGED:
            # The user took ownership; do not intervene. Expire so it can be re-raised if still needed.
            self.alerts.expire(alert_id, "deadline_passed_after_acknowledgement")
            return

        if not assist:
            # Keep alerting/escalating, but perform no optional automatic action.
            self.alerts.expire(alert_id, "deadline_passed_manual_assist_disabled")
            return

        device = alert["device_id"]
        profile = settings_service.get_active_profile()
        snapshot = device_state.get(device)
        wants_on = alert["type"] == A.WATERING_REQUIRED

        still_needed = False
        if profile is not None and snapshot is not None and device_state.moisture_usable(snapshot):
            fresh = device_state.freshness(snapshot, profile["sensor_freshness_s"], now)["status"] == "fresh"
            pump_on = self._pump_on(device)
            if wants_on:
                still_needed = fresh and not pump_on and snapshot.moisture <= profile["moisture_start_pct"]
            else:
                still_needed = fresh and pump_on and snapshot.moisture >= profile["moisture_stop_pct"]

        if not still_needed:
            self.alerts.resolve(alert_id, "condition_cleared_before_assist")
            return

        grace = profile["manual_assist_start_grace_s" if wants_on else "manual_assist_stop_grace_s"]
        latest = ai_recommendations.latest(device)
        rec_id = alert.get("recommendation_id") or (latest["recommendation_id"] if latest else None)

        outcome = self.controller.request(
            wants_on, "MANUAL_ASSIST", device_id=device, alert_id=alert_id, recommendation_id=rec_id,
            reason=f"manual_assist: no response within {grace}s grace period",
            correlation_id=alert_id,
        )
        details = {"elapsed_grace_s": round(now - alert["created_ts"], 1), "grace_s": grace,
                   "ai_recommendation_id": rec_id, "command_id": outcome.command_id,
                   "trigger": "alert_deadline", "alert_type": alert["type"]}

        if outcome.accepted:
            self.alerts.mark_action(alert_id, outcome.command_id, resolution="manual_assist", details=details)
            event_log.record_event(
                ET.MANUAL_ASSIST_ACTION, severity="warning", source_component=COMPONENT, device_id=device,
                alert_id=alert_id, command_id=outcome.command_id, recommendation_id=rec_id, status="accepted",
                reason=f"Manual Assist turned the pump {'ON' if wants_on else 'OFF'} after the grace period",
                details=details, now=now,
            )
            self.alerts.create(
                A.MANUAL_ASSIST_ACTED, device, severity="warning", cycle_key=f"assist:{outcome.command_id}",
                profile=profile, moisture=snapshot.moisture,
                message=f"Manual Assist turned the pump {'ON' if wants_on else 'OFF'} because there was no "
                        f"response within {grace}s.",
            )
        else:
            self.alerts.expire(alert_id, f"assist_rejected:{outcome.reason}", details)
            event_log.record_event(
                ET.MANUAL_ASSIST_SKIPPED, severity="warning", source_component=COMPONENT, device_id=device,
                alert_id=alert_id, command_id=outcome.command_id, status="rejected",
                reason=f"Controller refused the Manual Assist action: {outcome.reason}", details=details, now=now,
            )

    # ------------------------------------------------------------------ user interaction
    def note_user_command(self, outcome, device_id: str | None, actor: str | None = None) -> None:
        """Link an accepted user pump command to the alert it answers."""
        if not outcome.accepted or not device_id:
            return
        alert_type = A.WATERING_REQUIRED if outcome.desired_state else A.STOP_WATERING
        for alert in self.alerts.open_for(device_id, alert_type):
            self.alerts.mark_action(alert["alert_id"], outcome.command_id, resolution="user_command",
                                    actor=actor, details={"command_id": outcome.command_id})

    def respond_to_recommendation(self, recommendation_id: str, response: str, *,
                                  actor: str | None = None) -> dict[str, Any]:
        """The user accepts or rejects an AI recommendation (MANUAL workflow)."""
        rec = ai_recommendations.get(recommendation_id)
        if rec is None:
            raise EngineError("not_found", "Recommendation not found.")
        if response not in ("accept", "reject"):
            raise EngineError("invalid_response", "response must be 'accept' or 'reject'.")
        if rec["user_response"]:
            raise EngineError("already_answered", "This recommendation already has a response.")

        if response == "reject":
            ai_recommendations.record_user_response(recommendation_id, "reject", actor=actor, now=self._clock())
            return {"recommendation": ai_recommendations.get(recommendation_id), "command": None}

        rtype = rec["predicted_class"]
        if rtype not in ("WATERING_REQUIRED", "STOP_WATERING", "WATERING_REQUIRED_SOON"):
            raise EngineError("not_actionable", "Only a watering or stop recommendation can be accepted.")

        if rtype == "WATERING_REQUIRED_SOON":
            # A prediction is never a pump command: accepting it only acknowledges the notice.
            ai_recommendations.record_user_response(recommendation_id, "accept", actor=actor, now=self._clock())
            for alert in self.alerts.open_for(rec["device_id"], A.WATERING_SOON):
                self.alerts.acknowledge(alert["alert_id"], actor=actor)
            return {"recommendation": ai_recommendations.get(recommendation_id), "command": None}

        profile = settings_service.get_active_profile()
        limit = profile["sensor_freshness_s"] if profile else 60
        if self._clock() - rec["created_ts"] > limit:
            raise EngineError("recommendation_stale", "The recommendation is too old; wait for a new one.")

        outcome = self.controller.request(
            rtype == "WATERING_REQUIRED", "USER", device_id=rec["device_id"], requested_by=actor,
            reason="accepted_ai_recommendation", recommendation_id=recommendation_id,
            correlation_id=recommendation_id,
        )
        ai_recommendations.record_user_response(
            recommendation_id, "accept", command_id=outcome.command_id, actor=actor, now=self._clock())
        self.note_user_command(outcome, rec["device_id"], actor)
        return {"recommendation": ai_recommendations.get(recommendation_id), "command": outcome.to_dict()}

    # ------------------------------------------------------------------ notices
    def _notice(self, alert_type: str, device_id: str, message: str, profile: dict | None) -> None:
        self.alerts.create(alert_type, device_id, message=message, severity="warning",
                           cycle_key="notice", profile=profile)
