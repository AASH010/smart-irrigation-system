"""The circuit documentation must agree with the firmware configuration."""

import json
import re
from pathlib import Path

import pytest

from helpers_schema import BACKEND

HARDWARE = BACKEND.parents[1] / "01_hardware"
CONFIG_H = HARDWARE / "firmware" / "include" / "config.h"
CIRCUITS = HARDWARE / "circuits"

pytestmark = pytest.mark.skipif(not CONFIG_H.exists() or not CIRCUITS.exists(), reason="hardware folder not present")


def config_values():
    values = {}
    for name, value in re.findall(r"^#define\s+(\w+)\s+([^\s/]+)", CONFIG_H.read_text(encoding="utf-8"), re.M):
        values[name] = value
    return values


def pinmap():
    return json.loads((CIRCUITS / "pinmap.json").read_text(encoding="utf-8"))


def test_pinmap_equals_the_firmware_configuration():
    config, pins = config_values(), pinmap()
    expected = {
        "rs485_rx_from_max485_ro": "PIN_RS485_RX", "rs485_tx_to_max485_di": "PIN_RS485_TX",
        "rs485_de_re": "PIN_RS485_DE_RE", "i2c_sda": "PIN_I2C_SDA", "i2c_scl": "PIN_I2C_SCL",
        "relay_in": "PIN_RELAY",
    }
    for key, macro in expected.items():
        assert pins["esp32_gpio"][key] == int(config[macro]), key
    assert pins["relay_active_level"] == int(config["RELAY_ACTIVE_LEVEL"])
    assert int(pins["oled_i2c_address"], 0) == int(config["OLED_I2C_ADDRESS"], 0)
    assert pins["modbus"]["baud"] == int(config["MODBUS_BAUD"])
    assert pins["modbus"]["slave_id"] == int(config["MODBUS_SLAVE_ID"])


def test_wiring_document_and_diagram_mention_every_pin():
    gpios = [f"GPIO{n}" for n in pinmap()["esp32_gpio"].values()]
    document = (CIRCUITS / "wiring" / "WIRING.md").read_text(encoding="utf-8")
    diagram = (CIRCUITS / "schematics" / "wiring_diagram.svg").read_text(encoding="utf-8")
    for gpio in gpios:
        assert gpio in document, f"{gpio} missing from WIRING.md"
        assert gpio in diagram, f"{gpio} missing from wiring_diagram.svg (regenerate it)"
    assert "COMMON GND" in diagram


def test_document_states_the_confirmed_facts():
    document = (CIRCUITS / "wiring" / "WIRING.md").read_text(encoding="utf-8")
    assert "active-LOW" in document and "U8g2" in document
    assert "voltage divider" in document.lower()
