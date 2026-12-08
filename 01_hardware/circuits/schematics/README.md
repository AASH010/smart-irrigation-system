# Schematics

| File | What it is |
|---|---|
| `wiring_diagram.svg` | connection diagram of the whole station (vector, text stays searchable) |
| `wiring_diagram.png` | the same picture as an image |
| `generate_wiring_diagram.py` | script that draws both from `../pinmap.json` (pin numbers and relay polarity) |

Regenerate after changing a pin: edit `../pinmap.json` **and** `firmware/include/config.h`, then

```bash
python generate_wiring_diagram.py      # SVG needs nothing; the PNG needs cairosvg or playwright (+ chromium)
```

This is a **connection diagram** (who connects to whom), drawn as a flat 2D vector (plain SVG, no PCB data). It is not a KiCad / Fritzing project and
not a PCB schematic. If you later design a PCB or a perfboard layout, add the KiCad project (or the Fritzing file)
here, together with a PDF export so people can open it without the program.
