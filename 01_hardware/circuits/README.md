# Circuits

Documentation of the station's electrical circuit.

```
circuits/
├── pinmap.json            pin numbers (must equal firmware/include/config.h)
├── wiring/
│   └── WIRING.md          pin map, connection table, safety notes, power, BOM, bring-up checklist
└── schematics/
    ├── wiring_diagram.svg / .png
    ├── generate_wiring_diagram.py
    └── README.md
```

Rules: the numbers must match `firmware/include/config.h` (a backend test fails if they do not), anything not yet
measured is tagged `[TBD]`, and every wiring change goes in the change log at the end of `WIRING.md`. Never put
passwords or other secrets in this folder.
