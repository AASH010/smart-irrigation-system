# AeroSoil frontend

A build-free web app (plain ES modules + CSS) for the AeroSoil backend in `../backend`. It talks to the **real** REST API; it does not invent endpoints.

## Run it

```bash
# 1. backend (see ../backend/TESTING_GUIDE.md)
cd ../backend && pip install -r requirements.txt && python -m api.main      # http://127.0.0.1:8000
# 2. 3D models need Three.js once (internet needed once):
cd ../frontend && npm run vendor
# 3. serve the app
npm start                                                                    # http://127.0.0.1:5173
```

Login (mock, browser-only): `admin` / `123456` (constants in `js/config.js`). If the backend sets `API_AUTH_TOKEN`, enter it in Settings → Connection (or in onboarding when asked). The API address defaults to `http://127.0.0.1:8000`; the backend allows all origins in development (`CORS_ALLOWED_ORIGINS`).

## What is where

| Path | Purpose |
|---|---|
| `index.html`, `css/`, `js/main.js` | entry, design tokens (`tokens.css`), shell |
| `js/api.js` | the only code that talks to the backend (routes listed there) |
| `js/store.js` | polling (3 s pump/telemetry/alerts, 5 s health/settings, 15 s history/AI) and derived state |
| `js/pages/*.js` | landing, login, onboarding, dashboard, structure, health, log, settings, about |
| `js/settingsform.js` | the single settings system shared by Settings and Onboarding |
| `js/three-scenes.js` | procedural Three.js scenes (ESP32, neural network, MQTT gateway, database server) |
| `assets/` | supplied logo, loop video/GIF, wiring diagram; `AeroSoil_Logo_transparent.png` is a derived, background-keyed crop of the supplied logo (same colours) |
| `tests/` | `mock-backend.mjs` (TEST fixture, **not** the backend), `e2e.mjs` (Playwright), `screens/` (screenshots from the last run) |

## Tests

```bash
npm i -D playwright && npx playwright install chromium
npm test          # starts the static server + the mock backend, drives Chromium, prints PASS/FAIL
```

The mock backend only proves the frontend handles the response *shapes* read from the backend source. It does not prove the real backend works.

## Not in the backend (so not faked here)

No WebSocket/SSE (the app polls), no hardware "activation" endpoint (onboarding verifies health/telemetry instead and never sends a pump command), no default plant profile (by design), no user system (one shared token), no endpoint exposing `ENABLE_PHYSICAL_PUMP` (the pump card shows the mode the ESP32 reports, if any).
