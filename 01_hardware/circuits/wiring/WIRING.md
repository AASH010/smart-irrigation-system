# AeroSoil station: wiring

Connection tables, pin map, bill of materials, power notes and a bring-up checklist for the station
(ESP32 + SN-3002-TR-ECTH soil sensor + MAX485 + OLED + relay + pump).
The picture is `../schematics/wiring_diagram.svg` (PNG next to it; the manual toggle switch was removed in v2). Pin numbers live in `../pinmap.json`
and must equal `../../firmware/include/config.h` (a backend test checks this).

**Where each fact comes from**

| Tag | Meaning |
|---|---|
| `[diagram]` | the current wiring diagram (`../schematics/wiring_diagram.svg`) |
| `[guide]` | the sensor wiring guide (SN-3002-TR-ECTH) |
| `[config]` | `firmware/include/config.h` |
| `[owner]` | confirmed by the project owner |
| `[typical]` | common practice, **confirm for your parts** |
| `[TBD]` | not known yet: fill it in |

> Nobody has measured this circuit yet. Everything here is built from the wiring guide, `config.h` and the owner's
> answers. Anything tagged `[typical]` or `[TBD]` must be confirmed against your actual parts.

## 1. ESP32 pin map `[config]`

| ESP32 pin | Signal | Connected to |
|---|---|---|
| GPIO16 (RX2) | RS485 receive | MAX485 RO (through a voltage divider if the MAX485 runs at 5 V) |
| GPIO17 (TX2) | RS485 transmit | MAX485 DI |
| GPIO4 | RS485 direction | MAX485 DE + RE tied together (HIGH = transmit, LOW = receive) |
| GPIO21 | I²C SDA | OLED SDA |
| GPIO22 | I²C SCL | OLED SCL |
| GPIO25 | relay control | relay module IN (**active-HIGH**: HIGH = relay on) |
| 3V3 | 3.3 V | OLED VCC |
| GND | ground | OLED GND, and the common GND |

Other settings `[config]`: OLED I²C address 0x3C, library U8g2 `SSD1306_128X32_UNIVISION` `[owner]`;
Modbus 4800 baud (the sensor supports 4800 or 9600) and slave id 1 `[TBD: confirm both]`.

## 2. Connections

| # | From | To | Tag | Notes |
|---|---|---|---|---|
| 1 | Power supply + | Sensor brown (VCC) | `[guide]` | sensor accepts 5 V to 30 V |
| 2 | 12 V → 5 V buck OUT+ | Relay module VCC | `[diagram]` | the relay module is a 5 V part; never feed it 12 V |
| 3 | Power supply GND | **common GND** | `[guide]` | one common GND for every part |
| 4 | Sensor black (GND) | common GND | `[guide]` | |
| 5 | Sensor yellow (485A) | MAX485 A | `[guide]` | never to the ESP32 or the relay |
| 6 | Sensor blue (485B) | MAX485 B | `[guide]` | never to the ESP32 or the relay |
| 7 | MAX485 RO | ESP32 GPIO16 | `[guide]` | divider if the MAX485 runs at 5 V (section 4) |
| 8 | MAX485 DI | ESP32 GPIO17 | `[guide]` | |
| 9 | MAX485 DE + RE (tied) | ESP32 GPIO4 | `[guide]` | |
| 10 | MAX485 GND | common GND | `[guide]` | |
| 11 | MAX485 VCC | ESP32 3V3 | `[diagram]` | the diagram powers it from 3.3 V: use a 3.3 V-capable module (MAX3485 type); with a 5 V-only MAX485 use 5 V + the divider in section 4 |
| 12 | OLED VCC / GND | ESP32 3V3 / GND | `[guide]` | |
| 13 | OLED SDA / SCL | ESP32 GPIO21 / GPIO22 | `[guide]` | |
| 14 | Relay IN | ESP32 GPIO25 | `[guide]` | active-HIGH; a 10 kΩ pull-down from IN to GND keeps the relay off while GPIO25 floats at boot `[typical]` |
| 15 | Relay GND | common GND | `[guide]` | |
| 16 | Relay COM / NO / NC | pump load only | `[guide]` | see section 3 |
| 17 | ESP32 GND | common GND | `[guide]` | |
| 18 | ESP32 power | VIN from the 5 V buck output (or USB 5 V) | `[diagram]` | never connect 12 V to VIN |
| 19 | Power supply + / GND | buck IN+ / IN− (12 V → 5 V) | `[diagram]` | the buck output feeds ESP32 VIN and the relay VCC |
| 20 | Pump supply + (12 V) | relay COM | `[diagram]` | NO goes to the pump +, pump − to GND; flyback diode across the pump |

Sensor cable colours `[guide]`: brown = VCC, black = GND, yellow = A, blue = B. If a cut USB cable is used for
power, use only red (+5 V) and black, and insulate the white and green wires.

## 3. Relay and pump

* The relay module is **active-HIGH**: GPIO25 HIGH switches the relay on, LOW switches it off
  (`RELAY_ACTIVE_LEVEL 1`). The firmware sets the pin to the OFF level (LOW) before it becomes an output, and a 10 kΩ
  pull-down from IN to GND keeps it off while the pin floats during reset, so the relay should not click at boot.
* The pump is connected to the relay's COM / NO / NC contacts only `[guide]`. Load wiring (as in the diagram): +12 V
  to COM, NO to the pump +, pump - to GND. A flyback diode (1N4007, cathode on the pump +) sits across the pump. With NO, the pump is off whenever the relay is off.
  Confirm with your pump's datasheet (voltage, current, AC or DC; a DC motor usually wants a flyback diode).
* **The firmware keeps the pump simulated** (`ENABLE_PHYSICAL_PUMP 0`): GPIO25 is not driven until you enable it after
  supervised hardware validation.

## 4. Voltage divider on MAX485 RO

GPIO16 is a 3.3 V pin. If the MAX485 module is powered from 5 V, its RO output swings to 5 V and **must** be divided.
Example `[typical, not from the guide]`: RO → 1 kΩ → GPIO16 node → 2 kΩ → GND gives about 3.3 V from 5 V
(5 V × 2 / (1 + 2)). Measure the GPIO16 node with a multimeter before connecting it: it must never exceed 3.3 V.
If the MAX485 module runs from 3.3 V (as in the diagram), no divider is needed.

## 5. Power `[TBD where marked]`

| Part | Supply | Current | Tag |
|---|---|---|---|
| Sensor SN-3002-TR-ECTH | 5 V to 30 V | [TBD: datasheet] | `[guide]` |
| ESP32 board | VIN 5 V from the buck (or USB), 3.3 V logic | [TBD: board and Wi-Fi peaks] | `[diagram]` |
| MAX485 module | 3.3 V from the ESP32 (diagram) | [TBD] | `[diagram]` |
| OLED | 3.3 V from the ESP32 | [TBD] | `[guide]` |
| Relay module | 5 V from the buck | [TBD: coil current] | `[diagram]` |
| Pump | 12 V | [TBD: usually the largest load] | |

Add the currents from the datasheets and keep a margin. If the pump draws much more than everything else, a separate
supply for it is worth considering `[typical]`.

## 6. Bill of materials

| Qty | Part | Spec | Tag |
|---|---|---|---|
| 1 | ESP32 dev board | PlatformIO board `esp32dev` | `[config]` |
| 1 | Soil sensor | SN-3002-TR-ECTH (RS485 / Modbus RTU) | `[guide]` |
| 1 | RS485 transceiver module | MAX485, TTL ↔ RS485 | `[guide]` |
| 1 | OLED display | 128×32, I²C, SSD1306 family | `[guide]` |
| 1 | Relay module | 1 channel, 5 V, active-HIGH (high-level trigger) | |
| 1 | Buck converter | 12 V → 5 V, enough current for the ESP32 + relay coil | `[diagram]` |
| 1 | Flyback diode | 1N4007 across the DC pump | `[typical]` |
| 1 | Resistor | 10 kΩ, relay IN pull-down | `[typical]` |
| 1 | Pump | DC, 12 V; current [TBD] | |
| 1 | Power supply | battery or charger, 5 V to 30 V | `[guide]` |
| 2 | Resistors | voltage divider, example 1 kΩ + 2 kΩ, only if the MAX485 runs at 5 V | `[typical]` |
| – | Wire, connectors, USB cable (programming) | | |
| – | Recommended: fuse on the pump supply, sealed connectors / enclosure for outdoor use, 120 Ω RS485 termination for long cable runs | | `[typical]` |

## 7. Check before powering up

1. Compare every wire with the diagram. Yellow and blue go to the MAX485, never to the ESP32 or the relay.
2. With the power off, check with a multimeter that every GND point is connected to the common GND, and that there is
   no short between + and GND.
3. Check the polarity of the supply on the sensor and the relay.
4. If the MAX485 runs at 5 V: power only the MAX485, measure the divided RO voltage at the GPIO16 node (≤ 3.3 V).
5. Keep the pump disconnected for the first power-up.

## 8. Bring-up order

1. Flash the bench build (`pio run -e esp32dev-sim -t upload`): fake readings. Confirm Wi-Fi, NTP time, MQTT and that
   the backend stores the messages. The OLED shows W+ M+ T+.
2. Real sensor: flash `esp32dev`, set `SENSOR_DUMP_RAW 1`, and compare the raw registers with known conditions (dry
   air, a glass of water, a known pH buffer). Confirm baud rate, slave id and the first register address.
3. Relay without the pump: temporarily set `ENABLE_PHYSICAL_PUMP 1` with nothing on the contacts. Listen to the
   click: no click at boot, a click only when the pump is commanded on (GPIO25 HIGH = on).
4. Pump with a small amount of water, supervised. Measure the flow, then set the plant profile limits
   (`max_runtime_s`, `min_off_s`, thresholds) from the measurements.
5. Failure tests with the pump running: unplug the network, stop the broker, cover the sensor. The pump must stop.

## 9. Open items

First register address, baud rate and slave id; confirm the MAX485 module works at 3.3 V; relay coil current and that
the board really is high-level-trigger; buck converter current rating; pump current; ESP32 power source; the divider resistor values you actually use; enclosure and cable protection.

## 10. Change log

| Version | Change |
|---|---|
| v1 | First version from the wiring guide, `config.h` and the owner's answers (order of registers, active-LOW relay, U8g2 display). |
| v2 | Relay changed to **active-HIGH** (`RELAY_ACTIVE_LEVEL 1`, `pinmap.json` `relay_active_level` 1, firmware test and docs updated). New diagram: manual toggle switch removed, 12 V → 5 V buck added for ESP32 VIN and relay VCC, MAX485 on 3.3 V, 10 kΩ relay pull-down and pump flyback diode added, redrawn in a new 2D style. |
