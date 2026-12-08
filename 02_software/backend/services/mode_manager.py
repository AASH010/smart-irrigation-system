"""AUTO <-> MANUAL transitions with readiness checks (plan 5.1 / 5.6)."""

from __future__ import annotations

from typing import Any

from services import device_state, event_log
from services import event_types as ET
from services import settings_service
from services.alert_service import AlertService


class ModeChangeRejected(Exception):
    def __init__(self, blockers: list[str]) -> None:
        self.blockers = blockers
        super().__init__("; ".join(blockers))


class ModeManager:
    def __init__(self, *, controller, ai, alerts: AlertService, clock) -> None:
        self._controller = controller
        self._ai = ai
        self._alerts = alerts
        self._clock = clock

    def auto_readiness(self) -> tuple[bool, list[str]]:
        """Everything AUTO needs before it may take decisions."""
        blockers: list[str] = []
        profile = settings_service.get_active_profile()

        if profile is None:
            blockers.append("plant_profile_missing")

        # AUTO is rule-based (plan change 001): it does not depend on the AI, so AI availability is never a blocker.

        if settings_service.emergency_stop_active():
            blockers.append("emergency_stop_active")

        device = device_state.default_device()
        if device is None:
            blockers.append("no_telemetry_received")
        elif profile is not None:
            fresh = device_state.freshness(device_state.get(device), profile["sensor_freshness_s"], self._clock())
            if fresh["status"] != "fresh":
                blockers.append(f"telemetry_{fresh['status']}")

        return not blockers, blockers

    def switch(self, mode: str, *, actor: str | None = None, reason: str | None = None) -> dict[str, Any]:
        if mode not in settings_service.MODES:
            raise settings_service.SettingsError(f"mode must be one of {settings_service.MODES}")

        current = settings_service.get_mode()
        previous = current["mode"]

        if mode == previous and not current["is_default"]:
            return {"mode": mode, "previous": previous, "changed": False}

        if mode == "AUTO":
            ready, blockers = self.auto_readiness()
            if not ready:
                event_log.record_event(
                    ET.MODE_CHANGE_REJECTED, severity="warning", source_component="mode_manager",
                    user_id=actor, status="rejected", reason="; ".join(blockers),
                    details={"requested": mode, "previous": previous, "blockers": blockers},
                )
                raise ModeChangeRejected(blockers)

        pump = self._controller.status()
        settings_service.persist_mode(
            mode, actor=actor, reason=reason,
            details={
                "previous": previous,
                # runtime accounting is never reset by a mode switch
                "pump": {"commanded_state": pump.get("commanded_state"),
                         "reported_state": pump.get("reported_state"),
                         "running_for_s": pump.get("running_for_s")},
            },
        )

        if mode == "AUTO":
            self._alerts.cancel_open("mode_changed_to_auto")

        return {"mode": mode, "previous": previous, "changed": True}
