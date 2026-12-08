"""Draws schematics/wiring_diagram.svg and .png from pinmap.json.

    python generate_wiring_diagram.py

The pin numbers and the relay polarity come from ../pinmap.json, which a backend test keeps equal to
firmware/include/config.h. This is a CONNECTION diagram (who connects to whom), not a PCB schematic.

No third-party package is needed for the SVG. The PNG is rendered with cairosvg or, if that is missing,
with Playwright + Chromium (pip install playwright && playwright install chromium). If neither is available the
SVG is still written and the script says so.
"""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PINMAP = json.loads((HERE.parent / "pinmap.json").read_text())
PINS = PINMAP["esp32_gpio"]
ACTIVE = PINMAP["relay_active_level"]            # 1 = active-HIGH, 0 = active-LOW

W, H = 1920, 1190
DY = 80                                          # the drawing is shifted down to leave room for the header

# ----------------------------------------------------------------------------- palette
BG1, BG2 = "#0a0f1e", "#131c38"
INK, MUTED = "#e8eefc", "#8c9bb8"
C = dict(
    v12="#ff3b57", v5="#ff9a1f", v33="#f9a8d4", gnd="#b4c0d4",
    a="#ffe14d", b="#3d8bff", brown="#c88a52", black="#8b97ab",
    ro="#4ade80", di="#c084fc", de="#22d3ee",
    sda="#a3e635", scl="#818cf8", relay="#ff4fd8", pump="#9aa7bd",
)

out = []
wires = []        # (path, color, width) -> drawn first, under the boards
overlay = []      # pills, junction dots ... drawn last


def add(s):
    out.append(s)


def rpath(pts, r=12):
    """Polyline with rounded corners."""
    d = f"M{pts[0][0]},{pts[0][1]}"
    for i in range(1, len(pts) - 1):
        (x0, y0), (x1, y1), (x2, y2) = pts[i - 1], pts[i], pts[i + 1]

        def toward(ax, ay, bx, by):
            dx, dy = bx - ax, by - ay
            n = max((dx * dx + dy * dy) ** 0.5, 1e-9)
            k = min(r, n / 2) / n
            return ax + dx * k, ay + dy * k

        px, py = toward(x1, y1, x0, y0)
        qx, qy = toward(x1, y1, x2, y2)
        d += f" L{px:.1f},{py:.1f} Q{x1},{y1} {qx:.1f},{qy:.1f}"
    d += f" L{pts[-1][0]},{pts[-1][1]}"
    return d


def wire(pts, color, w=5):
    wires.append((rpath(pts), color, w))


def node(x, y, color):
    overlay.append(f'<circle cx="{x}" cy="{y}" r="6.5" fill="{color}" stroke="{BG1}" stroke-width="2.5"/>')


def pill(x, y, text_, color, size=12, pad=9):
    tw = len(text_) * size * 0.62 + pad * 2
    overlay.append(
        f'<rect x="{x - tw / 2:.1f}" y="{y - size * 0.95:.1f}" width="{tw:.1f}" height="{size * 1.9:.1f}" rx="{size:.1f}" '
        f'fill="{BG1}" stroke="{color}" stroke-width="1.6"/>'
        f'<text x="{x}" y="{y + size * 0.36:.1f}" text-anchor="middle" font-size="{size}" font-weight="700" fill="{color}">{text_}</text>')


def text(x, y, s, size=13, fill=INK, anchor="middle", weight="600", extra=""):
    return f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" font-weight="{weight}" fill="{fill}" {extra}>{s}</text>'


def pin_dot(x, y, color, r=6.5):
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{color}" stroke="{BG1}" stroke-width="2.5"/>'


# ============================================================================= wiring plan
GND_Y, V12_Y, V5_Y = 975, 915, 855

# --- power supply -> rails
wire([(290, 810), (340, 810), (340, V12_Y), (1530, V12_Y)], C["v12"])                    # +12 V rail
wire([(290, 870), (315, 870), (315, GND_Y), (1840, GND_Y)], C["gnd"], 9)                 # common GND bus
# --- sensor (black=GND, brown=+12 V, blue=B, yellow=A)
wire([(150, 370), (150, 700), (315, 700), (315, 870)], C["black"])
wire([(175, 370), (175, 680), (340, 680), (340, 810)], C["brown"])
wire([(200, 370), (200, 445), (450, 445)], C["b"])
wire([(225, 370), (225, 400), (450, 400)], C["a"])
# --- buck converter 12 V -> 5 V
wire([(420, 815), (420, V12_Y)], C["v12"])
wire([(450, 815), (450, GND_Y)], C["gnd"])
wire([(510, 815), (510, GND_Y)], C["gnd"])
wire([(540, 815), (540, V5_Y), (1380, V5_Y)], C["v5"])                                   # +5 V rail
# --- MAX485 <-> ESP32
wire([(640, 300), (730, 300)], C["v33"])
wire([(652, 345), (730, 345)], C["de"])
wire([(640, 385), (730, 385)], C["ro"])
wire([(640, 425), (730, 425)], C["di"])
wire([(640, 465), (700, 465), (700, GND_Y)], C["gnd"])
wire([(730, 600), (700, 600)], C["gnd"])
wire([(730, 500), (670, 500), (670, V5_Y)], C["v5"])                                                 # ESP32 VIN
# --- OLED
wire([(1030, 240), (1160, 240), (1160, 185)], C["gnd"])
wire([(1030, 285), (1210, 285), (1210, 185)], C["v33"])
wire([(1030, 330), (1260, 330), (1260, 185)], C["sda"])
wire([(1030, 375), (1310, 375), (1310, 185)], C["scl"])
# --- relay
wire([(1030, 470), (1300, 470), (1300, 430), (1420, 430)], C["relay"])                  # GPIO25 -> IN
wire([(1340, 430), (1340, 490)], C["relay"], 3)                                          # pull-down branch
wire([(1420, 490), (1340, 490), (1340, GND_Y)], C["gnd"])
wire([(1420, 540), (1380, 540), (1380, V5_Y)], C["v5"])
wire([(1530, 605), (1530, V12_Y)], C["v12"])                                             # COM <- +12 V
wire([(1590, 605), (1590, 650), (1650, 650), (1650, 690)], C["pump"])                    # NO -> pump +
wire([(1650, 650), (1740, 650)], C["pump"], 3)                                           # flyback diode branch
wire([(1740, 690), (1740, 650), (1840, 650), (1840, GND_Y)], C["gnd"])

# junctions
for x, y, c in [(340, 810, "v12"), (315, 870, "gnd"), (700, 600, "gnd"), (1340, 430, "relay"), (1340, 490, "gnd"),
                (420, V12_Y, "v12"), (540, V5_Y, "v5"), (670, V5_Y, "v5"), (1380, V5_Y, "v5"), (1530, V12_Y, "v12"),
                (1650, 650, "pump"), (1740, 650, "gnd"), (450, GND_Y, "gnd"), (510, GND_Y, "gnd"), (700, GND_Y, "gnd"),
                (1340, GND_Y, "gnd"), (1840, GND_Y, "gnd")]:
    node(x, y, C[c])

# ============================================================================= SVG assembly
add(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
    f'font-family="Inter, \'Segoe UI\', \'DejaVu Sans\', Arial, sans-serif">')
add(f'''<defs>
  <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{BG1}"/><stop offset="1" stop-color="{BG2}"/></linearGradient>
  <pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse"><circle cx="1.5" cy="1.5" r="1.2" fill="#ffffff" opacity="0.07"/></pattern>
  <linearGradient id="silverV" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#e6ebf2"/><stop offset="1" stop-color="#8d98a8"/></linearGradient>
  <linearGradient id="pcbBlue" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2563eb"/><stop offset="1" stop-color="#1946b5"/></linearGradient>
  <linearGradient id="pcbBlack" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#262c3b"/><stop offset="1" stop-color="#171b27"/></linearGradient>
  <linearGradient id="psu" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2f3a52"/><stop offset="1" stop-color="#1b2338"/></linearGradient>
  <linearGradient id="buck" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0f9d7a"/><stop offset="1" stop-color="#0a7a60"/></linearGradient>
  <linearGradient id="pump" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#dfe5ee"/><stop offset="1" stop-color="#8e9aab"/></linearGradient>
  <linearGradient id="pumpHead" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#38bdf8"/><stop offset="1" stop-color="#0369a1"/></linearGradient>
  <linearGradient id="probe" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#9aa6b6"/><stop offset=".5" stop-color="#f3f6fa"/><stop offset="1" stop-color="#8793a4"/></linearGradient>
  <filter id="glow" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="5"/></filter>
</defs>''')
add(f'<rect width="{W}" height="{H}" fill="url(#bg)"/><rect width="{W}" height="{H}" fill="url(#grid)"/>')

# ----------------------------------------------------------------------------- header
add(text(60, 56, "AeroSoil Station", 38, INK, "start", "800"))
add(text(60, 84, "Wiring diagram  ·  ESP32 + SN-3002-TR-ECTH soil sensor + MAX485 + OLED + relay + pump", 15, MUTED, "start", "500"))
lvl = "HIGH" if ACTIVE else "LOW"
off = "LOW" if ACTIVE else "HIGH"
add(f'<rect x="1500" y="30" width="360" height="52" rx="26" fill="#0d2b22" stroke="#34d399" stroke-width="2"/>'
    f'<circle cx="1534" cy="56" r="8" fill="#34d399"/><circle cx="1534" cy="56" r="14" fill="#34d399" opacity=".25"/>'
    + text(1700, 51, f"RELAY: ACTIVE-{lvl}", 17, "#34d399", "middle", "800")
    + text(1700, 70, f"GPIO{PINS['relay_in']} {lvl} = pump ON   ·   {off} = OFF", 12.5, "#a7f3d0", "middle", "600"))

add(f'<g transform="translate(0,{DY})">')

# ----------------------------------------------------------------------------- wires (glow + hop halo + line)
add('<g filter="url(#glow)" opacity=".55">')
for d, c, w in wires:
    add(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="{w + 3}" stroke-linecap="round" stroke-linejoin="round"/>')
add('</g>')
for d, c, w in wires:
    add(f'<path d="{d}" fill="none" stroke="{BG1}" stroke-width="{w + 7}" stroke-linecap="round" stroke-linejoin="round"/>')
    add(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"/>')

# ----------------------------------------------------------------------------- rail labels
add(f'<rect x="900" y="{GND_Y + 14}" width="220" height="30" rx="15" fill="{BG1}" stroke="{C["gnd"]}" stroke-width="1.6"/>'
    + text(1010, GND_Y + 35, "COMMON GND", 15, C["gnd"], "middle", "800", 'letter-spacing="2"'))
add(text(1000, V12_Y - 12, "+12 V", 14, C["v12"], "middle", "800"))
add(text(1000, V5_Y - 12, "+5 V", 14, C["v5"], "middle", "800"))

# ----------------------------------------------------------------------------- POWER SUPPLY
add('<rect x="50" y="760" width="240" height="180" rx="18" fill="url(#psu)" stroke="#51607f" stroke-width="2"/>')
for i in range(6):
    add(f'<rect x="68" y="{780 + i * 10}" width="64" height="4" rx="2" fill="#0f1524"/>')
add(text(125, 887, "12V DC", 30, INK, "middle", "800"))
add(text(125, 912, "POWER SUPPLY", 13, MUTED, "middle", "700", 'letter-spacing="1.5"'))
add('<circle cx="262" cy="780" r="5" fill="#34d399"/><circle cx="262" cy="780" r="10" fill="#34d399" opacity=".25"/>')
add(f'<circle cx="270" cy="810" r="14" fill="{C["v12"]}" stroke="#7a1626" stroke-width="3"/><path d="M262,810h16M270,802v16" stroke="#fff" stroke-width="3" stroke-linecap="round"/>')
add(f'<circle cx="270" cy="870" r="14" fill="#1b2338" stroke="{C["gnd"]}" stroke-width="3"/><path d="M262,870h16" stroke="#fff" stroke-width="3" stroke-linecap="round"/>')
add(text(246, 816, "+", 18, "#fff", "end", "800"))
add(text(246, 876, "GND", 12, "#fff", "end", "800"))

# ----------------------------------------------------------------------------- BUCK 12V -> 5V
add(text(480, 722, "12V → 5V BUCK", 15, INK, "middle", "800"))
add(text(480, 740, "feeds ESP32 VIN + relay", 12, MUTED, "middle", "500"))
add('<rect x="400" y="750" width="160" height="65" rx="10" fill="url(#buck)" stroke="#5eead4" stroke-width="1.6"/>')
add('<circle cx="445" cy="778" r="17" fill="#cbd5e1" stroke="#64748b" stroke-width="3"/><circle cx="445" cy="778" r="7" fill="#64748b"/>')
add('<rect x="480" y="762" width="26" height="26" rx="4" fill="#3b82f6" stroke="#1e3a8a" stroke-width="2"/><circle cx="493" cy="775" r="6" fill="#e2e8f0"/><path d="M489,775h8" stroke="#475569" stroke-width="2"/>')
add('<rect x="515" y="764" width="30" height="14" rx="3" fill="#0b3b30"/>')
for x, lab, c in [(420, "IN+", C["v12"]), (450, "IN−", C["gnd"]), (510, "OUT−", C["gnd"]), (540, "OUT+", C["v5"])]:
    add(pin_dot(x, 815, c))
    add(text(x, 806, lab, 9.5, "#e6fffb", "middle", "800"))

# ----------------------------------------------------------------------------- SENSOR
add(text(185, 40, "SN-3002-TR-ECTH", 19, INK, "middle", "800"))
add(text(185, 60, "SOIL NPK SENSOR  ·  RS485 / MODBUS", 11.5, MUTED, "middle", "600", 'letter-spacing="1"'))
for x in (128, 208):
    add(f'<path d="M{x},82 L{x + 12},68 L{x + 24},82 L{x + 24},255 L{x},255 Z" fill="url(#probe)" stroke="#5b6778" stroke-width="2"/>')
    add(f'<path d="M{x + 12},92 V250" stroke="#ffffff" stroke-opacity=".35" stroke-width="3" stroke-linecap="round"/>')
add('<path d="M96,258 H274 V325 Q274,372 227,372 H143 Q96,372 96,325 Z" fill="#181d2a" stroke="#51607f" stroke-width="2.5"/>')
add('<rect x="108" y="270" width="154" height="10" rx="5" fill="#2a3246"/>')
add(text(185, 318, "RS485", 12, MUTED, "middle", "700", 'letter-spacing="2"'))
# sensor colour key
add(f'<rect x="290" y="292" width="150" height="84" rx="12" fill="{BG1}" stroke="#2c3857" stroke-width="1.5"/>')
for i, (lab, c) in enumerate([("BROWN · VCC", C["brown"]), ("BLACK · GND", C["black"]), ("YELLOW · A", C["a"]), ("BLUE · B", C["b"])]):
    add(f'<circle cx="308" cy="{312 + i * 19}" r="5.5" fill="{c}"/>' + text(322, 317 + i * 19, lab, 12.5, INK, "start", "700"))

# ----------------------------------------------------------------------------- MAX485
add(text(545, 262, "MAX485", 18, INK, "middle", "800"))
add(text(545, 279, "RS485-TO-TTL MODULE", 11.5, MUTED, "middle", "600", 'letter-spacing="1"'))
add('<rect x="450" y="286" width="190" height="214" rx="14" fill="url(#pcbBlue)" stroke="#7fb0ff" stroke-width="1.8"/>')
add('<rect x="436" y="384" width="26" height="80" rx="5" fill="#1d4ed8" stroke="#bfdbfe" stroke-width="1.5"/>')
add('<rect x="500" y="340" width="82" height="96" rx="6" fill="#0e1220" stroke="#334155" stroke-width="1.5"/>')
add('<circle cx="514" cy="354" r="4" fill="#475569"/>')
add(text(541, 392, "MAX485", 13, "#cbd5e1", "middle", "800"))
for i in range(4):
    add(f'<rect x="494" y="{352 + i * 22}" width="6" height="9" fill="#cbd5e1"/><rect x="582" y="{352 + i * 22}" width="6" height="9" fill="#cbd5e1"/>')
add('<rect x="480" y="458" width="20" height="9" rx="2" fill="#0b2a73"/><rect x="510" y="458" width="20" height="9" rx="2" fill="#0b2a73"/><rect x="540" y="458" width="36" height="9" rx="2" fill="#0b2a73"/>')
add('<circle cx="476" cy="316" r="5" fill="#34d399"/><circle cx="476" cy="316" r="10" fill="#34d399" opacity=".25"/>')
add(f'<path d="M640,332 H652 V358 H640" fill="none" stroke="{C["de"]}" stroke-width="4" stroke-linejoin="round"/>')
add(f'<path d="M652,345 H730" stroke="{C["de"]}" stroke-width="5" fill="none"/>')
for y, lab, c in [(300, "VCC 3.3V", C["v33"]), (332, "RE", C["de"]), (358, "DE", C["de"]), (385, "RO", C["ro"]), (425, "DI", C["di"]), (465, "GND", C["gnd"])]:
    add(pin_dot(640, y, c, 6))
    add(text(628, y + 4, lab, 11.5, "#fff", "end", "800"))
for y, lab, c in [(400, "A", C["a"]), (445, "B", C["b"])]:
    add(pin_dot(450, y, c, 6))
    add(text(470, y + 5, lab, 14, "#fff", "start", "800"))
pill(340, 400, "RS485 A", C["a"], 11.5)
pill(340, 445, "RS485 B", C["b"], 11.5)

# ----------------------------------------------------------------------------- ESP32
add(text(880, 182, "ESP32 DEV BOARD", 19, INK, "middle", "800", 'letter-spacing="1"'))
add('<rect x="730" y="200" width="300" height="500" rx="20" fill="url(#pcbBlack)" stroke="#5b6b8c" stroke-width="2.2"/>')
for yy in range(240, 660, 24):
    for xx in (730, 1030):
        add(f'<circle cx="{xx}" cy="{yy}" r="4" fill="#d4a017" opacity=".55"/>')
add('<path d="M810,238 V218 H826 V236 H842 V218 H858 V236 H874 V218 H890 V236 H906 V218 H922 V236 H938 V218 H950" fill="none" stroke="#d4a017" stroke-width="3.5" stroke-linejoin="round"/>')
add('<rect x="810" y="240" width="140" height="170" rx="6" fill="url(#silverV)" stroke="#5b6778" stroke-width="2"/>')
add(text(880, 300, "ESP-WROOM-32", 13, "#2b3445", "middle", "800"))
add(text(880, 318, "Wi-Fi + Bluetooth", 10.5, "#3d485c", "middle", "600"))
for i in range(3):
    add(f'<rect x="830" y="{338 + i * 18}" width="{100 - i * 22}" height="5" rx="2.5" fill="#556176" opacity=".5"/>')
add('<rect x="850" y="470" width="60" height="60" rx="5" fill="#0e1220" stroke="#334155" stroke-width="1.5"/>')
add(text(880, 505, "CP2102", 11, "#94a3b8", "middle", "800"))
add('<rect x="940" y="440" width="22" height="22" rx="3" fill="#0e1220" stroke="#334155" stroke-width="1.5"/>')
add('<rect x="840" y="650" width="80" height="50" rx="6" fill="url(#silverV)" stroke="#5b6778" stroke-width="2"/><rect x="852" y="662" width="56" height="26" rx="4" fill="#1b2231"/>')
add('<rect x="852" y="610" width="56" height="14" rx="3" fill="#0e1220"/>')
for x, lab in [(786, "EN"), (974, "BOOT")]:
    add(f'<circle cx="{x}" cy="660" r="13" fill="#2a3246" stroke="#64748b" stroke-width="2"/><circle cx="{x}" cy="660" r="7" fill="#cbd5e1"/>')
    add(text(x, 690, lab, 10, MUTED, "middle", "700"))
add('<circle cx="1002" cy="226" r="4.5" fill="#ef4444"/><circle cx="1002" cy="226" r="9" fill="#ef4444" opacity=".25"/>')
left = [(300, "3V3", C["v33"]), (345, f"GPIO{PINS['rs485_de_re']}", C["de"]), (385, f"GPIO{PINS['rs485_rx_from_max485_ro']}", C["ro"]),
        (425, f"GPIO{PINS['rs485_tx_to_max485_di']}", C["di"]), (500, "VIN", C["v5"]), (600, "GND", C["gnd"])]
right = [(240, "GND", C["gnd"]), (285, "3V3", C["v33"]), (330, f"GPIO{PINS['i2c_sda']}", C["sda"]),
         (375, f"GPIO{PINS['i2c_scl']}", C["scl"]), (470, f"GPIO{PINS['relay_in']}", C["relay"])]
for y, lab, c in left:
    add(pin_dot(730, y, c))
    add(text(744, y + 4.5, lab, 12.5, "#fff", "start", "800"))
for y, lab, c in right:
    add(pin_dot(1030, y, c))
    add(text(1016, y + 4.5, lab, 12.5, "#fff", "end", "800"))
add(text(744, 398, "RX2", 9.5, MUTED, "start", "600"))
add(text(744, 438, "TX2", 9.5, MUTED, "start", "600"))
add(text(1016, 343, "SDA", 9.5, MUTED, "end", "600"))
add(text(1016, 388, "SCL", 9.5, MUTED, "end", "600"))
add(text(744, 358, "DE+RE", 9.5, MUTED, "start", "600"))

# ----------------------------------------------------------------------------- OLED
add(text(1235, 30, "OLED DISPLAY", 17, INK, "middle", "800"))
add(text(1235, 48, '0.91" · I²C 0x3C · SSD1306 128×32', 11.5, MUTED, "middle", "600"))
add('<rect x="1130" y="60" width="210" height="104" rx="12" fill="url(#pcbBlue)" stroke="#7fb0ff" stroke-width="1.8"/>')
add('<circle cx="1146" cy="76" r="4.5" fill="#0b1630"/><circle cx="1324" cy="76" r="4.5" fill="#0b1630"/>')
add('<rect x="1150" y="70" width="170" height="60" rx="5" fill="#02060f" stroke="#1e3a8a" stroke-width="2"/>')
add(text(1164, 94, "pH 6.8   N 42", 15, "#67e8f9", "start", "700", 'font-family="DejaVu Sans Mono, monospace"'))
add(text(1164, 116, "M 38%   W+ M+ T+", 13, "#38bdf8", "start", "700", 'font-family="DejaVu Sans Mono, monospace"'))
for x, lab, c in [(1160, "GND", C["gnd"]), (1210, "VCC", C["v33"]), (1260, "SDA", C["sda"]), (1310, "SCL", C["scl"])]:
    add(pin_dot(x, 185, c, 6))
    add(text(x, 153, lab, 11.5, "#fff", "middle", "800"))

# ----------------------------------------------------------------------------- RELAY
add(text(1530, 352, "5V RELAY MODULE", 18, INK, "middle", "800"))
add(text(1530, 371, "1-CHANNEL  ·  HIGH-LEVEL TRIGGER", 11.5, "#34d399", "middle", "700", 'letter-spacing="1"'))
add('<rect x="1420" y="388" width="220" height="200" rx="14" fill="url(#pcbBlue)" stroke="#7fb0ff" stroke-width="1.8"/>')
add('<rect x="1470" y="410" width="110" height="96" rx="8" fill="#2f6fe8" stroke="#bfdbfe" stroke-width="2"/>')
add(text(1525, 447, "SRD-05VDC-SL-C", 11, "#e0ecff", "middle", "800"))
add(text(1525, 466, "10A 250VAC · 10A 30VDC", 9.5, "#bcd3ff", "middle", "600"))
add('<circle cx="1604" cy="418" r="6" fill="#ef4444"/><circle cx="1604" cy="418" r="12" fill="#ef4444" opacity=".3"/>')
add('<circle cx="1604" cy="440" r="6" fill="#34d399"/><circle cx="1604" cy="440" r="12" fill="#34d399" opacity=".3"/>')
add('<rect x="1600" y="470" width="26" height="14" rx="3" fill="#0b1630"/>')
add('<rect x="1445" y="560" width="170" height="44" rx="6" fill="#1d4ed8" stroke="#bfdbfe" stroke-width="2"/>')
for x, lab in [(1470, "NC"), (1530, "COM"), (1590, "NO")]:
    add(f'<circle cx="{x}" cy="582" r="12" fill="#cbd5e1" stroke="#64748b" stroke-width="2.5"/><path d="M{x - 6},582h12" stroke="#475569" stroke-width="2.5"/>')
    add(text(x, 553, lab, 12, "#fff", "middle", "800"))
add(pin_dot(1470, 605, "#6b7a90", 5.5))
add(pin_dot(1530, 605, C["v12"], 6))
add(pin_dot(1590, 605, C["pump"], 6))
for y, lab, c in [(430, "IN", C["relay"]), (490, "GND", C["gnd"]), (540, "VCC", C["v5"])]:
    add(pin_dot(1420, y, c))
    add(text(1436, y + 4.5, lab, 13, "#fff", "start", "800"))
# 10k pull-down keeps the relay off while GPIO25 floats at boot
add('<rect x="1329" y="448" width="22" height="30" rx="3" fill="#d6b98a" stroke="#6b4f1d" stroke-width="2"/>'
    '<path d="M1329,456h22M1329,463h22" stroke="#6b4f1d" stroke-width="2"/>')
add(text(1358, 462, "10 kΩ", 11, C["relay"], "start", "800"))
add(text(1358, 475, "pull-down", 9.5, MUTED, "start", "600"))

# ----------------------------------------------------------------------------- PUMP
add('<rect x="1630" y="700" width="86" height="110" rx="10" fill="url(#pump)" stroke="#5b6778" stroke-width="2"/>')
for i in range(5):
    add(f'<path d="M1630,{720 + i * 16}H1716" stroke="#6b7789" stroke-opacity=".5" stroke-width="2"/>')
add('<rect x="1716" y="716" width="28" height="78" rx="6" fill="#4a5568"/>')
add('<rect x="1744" y="708" width="62" height="94" rx="14" fill="url(#pumpHead)" stroke="#0c4a6e" stroke-width="2"/>')
add('<circle cx="1775" cy="755" r="22" fill="#075985" stroke="#7dd3fc" stroke-width="2.5"/>')
add('<path d="M1775,737 L1788,752 L1775,757 L1762,752 Z M1775,773 L1762,758 L1775,753 L1788,758 Z" fill="#bae6fd" opacity=".9"/>')
add('<rect x="1806" y="724" width="26" height="14" rx="4" fill="#0284c7" stroke="#0c4a6e" stroke-width="2"/>')
add('<rect x="1752" y="800" width="14" height="22" rx="4" fill="#0284c7" stroke="#0c4a6e" stroke-width="2"/>')
add(text(1700, 858, "DC WATER PUMP  ·  12 V", 16, INK, "middle", "800"))
add(pin_dot(1650, 690, C["v12"], 7))
add(pin_dot(1740, 690, C["gnd"], 7))
add(text(1650, 679, "+", 17, C["v12"], "middle", "800"))
add(text(1740, 679, "−", 20, C["gnd"], "middle", "800"))
# flyback diode (cathode bar on the + side)
add(f'<rect x="1676" y="636" width="52" height="28" fill="{BG1}"/>'
    f'<path d="M1708,640 L1708,660 L1690,650 Z" fill="{C["pump"]}"/><path d="M1688,639 V661" stroke="{C["pump"]}" stroke-width="3.5"/>')
add(text(1695, 628, "1N4007 flyback", 11.5, MUTED, "middle", "700"))

# ----------------------------------------------------------------------------- overlay (junctions + pills)
add(''.join(overlay))
add('</g>')

# ----------------------------------------------------------------------------- legend
LY = H - 52
add(f'<rect x="40" y="{LY - 26}" width="{W - 80}" height="52" rx="26" fill="{BG1}" stroke="#2c3857" stroke-width="1.5"/>')
items = [("+12 V", C["v12"]), ("+5 V", C["v5"]), ("+3.3 V", C["v33"]), ("GND", C["gnd"]), ("RS485 A", C["a"]), ("RS485 B", C["b"]),
         ("UART RX", C["ro"]), ("UART TX", C["di"]), ("DE/RE", C["de"]), ("I²C SDA", C["sda"]), ("I²C SCL", C["scl"]), ("Relay IN", C["relay"])]
x = 90
for lab, c in items:
    add(f'<rect x="{x}" y="{LY - 4}" width="30" height="8" rx="4" fill="{c}"/>' + text(x + 40, LY + 5, lab, 13.5, INK, "start", "700"))
    x += 40 + len(lab) * 8.6 + 28
add('</svg>')

svg = "\n".join(out)
svg_path = HERE / "wiring_diagram.svg"
svg_path.write_text(svg, encoding="utf-8")
print("wrote", svg_path)

# ----------------------------------------------------------------------------- PNG
png_path = HERE / "wiring_diagram.png"
try:
    import cairosvg
    cairosvg.svg2png(bytestring=svg.encode(), write_to=str(png_path), output_width=W * 2)
    print("wrote", png_path)
except ImportError:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=2)
            page.goto(svg_path.as_uri())
            page.screenshot(path=str(png_path))
            browser.close()
        print("wrote", png_path)
    except Exception as exc:                               # noqa: BLE001
        print("PNG not written (install cairosvg or playwright):", exc)
