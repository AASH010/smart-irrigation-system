"""Firmware <-> backend contract: same topics, compatible device id, and the pump ACK / command fields both sides use.

Reads the firmware's config.h (and its ACK fixtures) as text: nothing here talks to a broker or a device.
"""

import json
import pathlib
import re

FIRMWARE = pathlib.Path(__file__).resolve().parents[3] / "01_hardware" / "firmware"


def _define(text, name):
    m = re.search(rf'#define\s+{name}\s+"([^"]*)"', text)
    return m.group(1) if m else None


def _config_h():
    path = FIRMWARE / "include" / "config.h"
    if not path.exists():
        import pytest
        pytest.skip("firmware sources not present")
    return path.read_text(encoding="utf-8")


def test_topics_and_device_id_match_between_firmware_and_backend():
    cfg = _config_h()
    from config import mqtt_config
    backend = mqtt_config()
    assert _define(cfg, "TOPIC_PUMP_COMMAND") == backend.pump_topic
    assert _define(cfg, "TOPIC_PUMP_ACK") == backend.pump_ack_topic
    assert _define(cfg, "TOPIC_TELEMETRY") == backend.telemetry_topic
    assert _define(cfg, "DEVICE_ID") == "esp32_station_01"


def test_firmware_keeps_the_simulation_default():
    cfg = _config_h()
    assert re.search(r"#define\s+ENABLE_PHYSICAL_PUMP\s+0\b", cfg)


def test_firmware_ack_fixtures_are_understood_by_the_controller_fields():
    for name in ("pump_ack_accepted.json", "pump_ack_rejected_expired.json"):
        path = FIRMWARE / "test" / "fixtures" / name
        if not path.exists():
            continue
        ack = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(ack["command_id"], str) and ack["result"] in ("accepted", "rejected")
        assert isinstance(ack["reported_state"], bool)
        assert ack["operating_mode"] in ("SIMULATION", "PHYSICAL")        # reported by the device, not guessed
        assert isinstance(ack["processing_ms"], int)


def test_simulator_and_firmware_ack_have_the_same_keys():
    ack_keys = {"command_id", "device_id", "result", "reason", "reported_state", "timestamp",
                "operating_mode", "processing_ms"}
    fixture = FIRMWARE / "test" / "fixtures" / "pump_ack_accepted.json"
    if fixture.exists():
        assert set(json.loads(fixture.read_text(encoding="utf-8"))) == ack_keys
