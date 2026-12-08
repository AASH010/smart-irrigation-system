# AeroSoil — Hardware & Firmware Requirements

This document defines the hardware, firmware, development-tooling, programming-language, and communication requirements for the `01_hardware/` module.

## 1. Hardware platform

### Main controller
- **ESP32 DevKit / ESP32-DevKit V1** (`esp32dev` PlatformIO board target).
- Arduino framework for ESP32.
- 3.3 V GPIO logic.
- Wi-Fi connectivity for MQTT communication and NTP time synchronization.

### Sensors and peripherals
- **Soil sensor:** SN-3002-TR-ECTH, connected through RS485 and Modbus RTU.
- **RS485 transceiver:** MAX485-compatible module.
- **Display:** 128×32 OLED, SSD1306-compatible, I²C address `0x3C`.
- **Pump interface:** relay module connected to GPIO25. Current firmware keeps physical pump control disabled (`ENABLE_PHYSICAL_PUMP=0`); the pump is simulated until the hardware is validated.
- Regulated power supply appropriate for the sensor and the selected relay/module. All modules must share a common ground where required by the wiring design.

## 2. Firmware pin requirements

| Function | ESP32 pin / interface | Notes |
|---|---:|---|
| RS485 receive (RO) | GPIO16 / RX2 | Use level shifting or a voltage divider if the MAX485 output is 5 V. |
| RS485 transmit (DI) | GPIO17 / TX2 | UART2 transmit. |
| RS485 direction (DE + RE) | GPIO4 | HIGH = transmit, LOW = receive. |
| OLED SDA | GPIO21 | I²C data. |
| OLED SCL | GPIO22 | I²C clock. |
| Relay input | GPIO25 | Active-HIGH; physical actuation is disabled in the current firmware. |

Do not connect the sensor's RS485 A/B lines directly to ESP32 GPIO pins. Connect them through the RS485 transceiver.

## 3. Required software and development tools

### Required
- **PlatformIO Core (CLI)**, installed through the PlatformIO ecosystem.
- **Espressif32 platform** for PlatformIO (`espressif32`).
- **Arduino framework for ESP32** (managed by PlatformIO).
- A C++ toolchain compatible with the ESP32 Arduino build environment (installed/managed by PlatformIO).
- USB data cable and the appropriate USB-to-UART driver for the ESP32 board, if required by the host computer.

### Optional
- Visual Studio Code with the PlatformIO IDE extension.
- Serial terminal / PlatformIO Device Monitor, configured to **115200 baud**.
- Git for source control.

## 4. Required programming and data languages

| Language / format | Purpose | Requirement |
|---|---|---|
| **C++ (GNU++11 / C++11)** | ESP32 firmware, sensor handling, Modbus RTU, MQTT, pump-command handling, display, telemetry and native unit tests. | Required |
| **JSON** | Telemetry messages, test fixtures, and communication payloads exchanged with the backend. | Required |
| **Python 3** | Runtime used by PlatformIO Core and its tooling. It is not the firmware implementation language. | Required for the PlatformIO development environment |
| **INI** | PlatformIO project/build configuration in `platformio.ini`. | Required project configuration format |
| **C / C++ headers** | Hardware configuration, interfaces and compile-time settings (`.h`). | Required as part of the C++ codebase |

No JavaScript, TypeScript, Java, or PHP runtime is required by the current hardware firmware.

## 5. Firmware libraries and frameworks

The dependencies declared in `firmware/platformio.ini` are:

- `knolleary/PubSubClient` version `^2.8` — MQTT client.
- `olikraus/U8g2` version `^2.35.0` — OLED graphics/display driver.
- ESP32 Arduino core — Wi-Fi, UART, GPIO, I²C and system-time interfaces.
- PlatformIO Unity test framework — native unit tests (`env:native`).

The firmware implements its Modbus RTU framing/CRC logic in the project source; no separate Modbus library is currently declared.

## 6. Communication requirements

- **Sensor link:** RS485 using Modbus RTU.
- **Controller-to-backend link:** Wi-Fi and MQTT.
- **Time synchronization:** NTP; telemetry must not be published until the device clock is synchronized.
- **Telemetry format:** JSON, schema version 2, aligned with `02_software/backend/schemas/telemetry.schema.json`.
- **Default MQTT topics:**
  - Telemetry: `smart-irrigation/telemetry`
  - Pump commands: `smart-irrigation/actuators/pump`
  - Pump acknowledgements: `smart-irrigation/actuators/pump/ack`

Use an authenticated broker for anything beyond isolated testing. The public, unencrypted MQTT broker configuration is suitable only for temporary tests.

## 7. Build and test environments

The PlatformIO project currently defines three environments:

| Environment | Purpose | Command |
|---|---|---|
| `esp32dev` | Build firmware for the ESP32 board. | `pio run -e esp32dev` |
| `esp32dev-sim` | Bench mode with simulated sensor readings; no physical sensor required. | `pio run -e esp32dev-sim` |
| `native` | Run host-side unit tests without an ESP32 board. | `pio test -e native` |

To upload the normal firmware and open the serial monitor:

```bash
pio run -e esp32dev -t upload
pio device monitor -b 115200
```

Before building/running the device firmware, create `firmware/include/secrets.h` from `firmware/include/secrets.example.h` and enter the local Wi-Fi/MQTT settings. Do not commit `secrets.h` or credentials.

## 8. Configuration and items requiring hardware verification

The following values are not fully confirmed by the current project documentation and must be checked against the exact sensor datasheet and the physical installation before deployment:

- First Modbus register address (`SENSOR_REG_START`).
- Sensor Modbus baud rate (currently noted as either 4800 or 9600).
- Sensor Modbus slave ID (default currently assumed to be 1).
- Actual sensor register scaling and measured values under known conditions.
- RS485 A/B polarity and stable communication on the installed cable.
- Relay module electrical compatibility and active-HIGH behavior on the actual board.
- Pump power requirements, relay/contact ratings, electrical isolation and suitable protection.
- Maximum safe pump run time (`PUMP_DEVICE_MAX_ON_MS`).

**Safety / commissioning:** Keep physical pump actuation disabled until the relay, power path, failsafe behavior and pump installation have been independently checked. Test first with the pump disconnected or with a safe test load. Do not connect mains-voltage equipment unless the installation is designed and checked by a qualified person.

## 9. Source of truth

The firmware-specific implementation and wiring notes are maintained in:

- `01_hardware/firmware/README.md`
- `01_hardware/firmware/platformio.ini`
- `01_hardware/firmware/include/config.h`
- `01_hardware/firmware/include/secrets.example.h`

If this requirements document and the actual firmware configuration differ, review the source files and update this document accordingly.
