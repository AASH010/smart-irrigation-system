import { h, icon } from '../ui.js';
import { cap } from '../store.js';
import { buildShell } from '../shell.js';
import { state, subscribe, healthDots, telemetryStatus } from '../store.js';
// Node/edge content is taken ONLY from verified sources: assets/wiring_diagram.png + 01_hardware/circuits/pinmap.json (hardware),
// 02_software/backend services/routes (software), 03_ai models + services/ai_service.py (AI). Nothing else is drawn.
const NS = 'http://www.w3.org/2000/svg';
const G = {
  hardware: { label: 'Hardware', sub: 'ESP32 station', health: 'hardware', nodes: [
    { id:'psu', t:'12 V supply', s:'+ common GND', x:60, y:400, d:'12 V DC power supply. Feeds the pump (via the relay) and the 12 V → 5 V buck converter.' },
    { id:'buck', t:'12→5 V buck', s:'feeds ESP32 VIN + relay', x:330, y:400, d:'Steps 12 V down to 5 V for the ESP32 VIN pin and the relay module.' },
    { id:'sensor', t:'SN-3002-TR-ECTH', s:'soil sensor · RS485', x:60, y:60, d:'Soil sensor with RS485 / Modbus output. Wires: brown VCC, black GND, yellow A, blue B. Modbus settings in pinmap.json: 4800 baud, slave id 1.' },
    { id:'max', t:'MAX485', s:'RS485 ↔ TTL', x:330, y:60, d:'RS485-to-TTL module (3.3 V). RO → GPIO16 (RX2), DI → GPIO17 (TX2), DE+RE → GPIO4.' },
    { id:'esp', t:'ESP32 dev board', s:'ESP-WROOM-32', x:330, y:225, d:'Reads the sensor over Modbus, publishes telemetry over MQTT, drives the relay and the OLED. Wi-Fi + Bluetooth.' },
    { id:'oled', t:'OLED 0.91″', s:'SSD1306 · I²C 0x3C', x:600, y:60, d:'128×32 display. SDA → GPIO21, SCL → GPIO22.' },
    { id:'relay', t:'5 V relay module', s:'GPIO25 · high-level trigger', x:600, y:225, d:'IN ← GPIO25 with a 10 kΩ pull-down. Per the wiring diagram and pinmap.json, GPIO25 HIGH = pump ON. WARNING: firmware include/config.h currently has RELAY_ACTIVE_LEVEL 0 (LOW = on), which contradicts the diagram, pinmap.json and WIRING.md. Resolve this before any physical pump use.' },
    { id:'pump', t:'DC water pump', s:'12 V · 1N4007 flyback', x:600, y:400, d:'12 V pump switched through the relay (COM/NO) with a 1N4007 flyback diode. The firmware only drives the relay when ENABLE_PHYSICAL_PUMP = 1; the dashboard shows the mode the device actually reports.' } ],
    edges: [['sensor','max','RS485 A/B'],['max','esp','UART2 + DE/RE'],['esp','oled','I²C'],['esp','relay','GPIO25'],['relay','pump','switched 12 V'],['psu','buck','12 V'],['buck','esp','5 V VIN']], hw:{ esp:'devices', sensor:'devices' } },
  software: { label: 'Software', sub: 'backend + frontend', health: 'mqtt', nodes: [
    { id:'mqtt', t:'MQTT broker', s:'localhost by default', x:60, y:225, d:'Carries telemetry from the ESP32 and pump commands/acknowledgements back.', hk:'mqtt' },
    { id:'sub', t:'Subscriber', s:'ingestion + validation', x:300, y:70, d:'Receives telemetry, validates it against the v2 schema, stores it, and sends invalid or failed messages to repair queues.', hk:'subscriber' },
    { id:'db', t:'Databases', s:'raw · telemetry · app', x:300, y:225, d:'Raw archive, primary telemetry database and the application database (settings, alerts, commands).', hk:'database' },
    { id:'ctl', t:'Pump controller', s:'safety-checked', x:300, y:385, d:'The single path to the pump. Applies mode, freshness, runtime, cool-down and emergency-stop rules.', hk:'pump_controller' },
    { id:'eng', t:'Decision engine', s:'AUTO · MANUAL · Assist', x:560, y:385, d:'Rule-based control. Raises start/stop alerts in Manual mode; Manual Assist steps in after the grace time.', hk:'alert_scheduler' },
    { id:'api', t:'REST API', s:'FastAPI', x:560, y:225, d:'Telemetry, pump, settings, plant profile, alerts, AI, logs and health routes. Polling-based: there is no WebSocket.', hk:'database' },
    { id:'log', t:'Event log', s:'audit trail', x:560, y:70, d:'Unified event log with lineage for every incoming message.', hk:'event_log' },
    { id:'web', t:'Web app', s:'this frontend', x:810, y:225, d:'This interface. It polls the REST API.' } ],
    edges: [['mqtt','sub','telemetry'],['sub','db','store'],['db','api','read'],['api','web','HTTP'],['api','ctl','commands'],['ctl','mqtt','pump cmd'],['sub','log','events'],['eng','ctl','AUTO / Assist'],['ctl','log','audit']] },
  ai: { label: 'AI', sub: 'forecast + recommendation', health: 'ai', nodes: [
    { id:'feat', t:'Feature builder', s:'recent valid readings', x:60, y:225, d:'Builds model inputs from recent valid telemetry. The backend keeps a short in-memory history per device.', hk:'ai' },
    { id:'tts', t:'Time-to-start model', s:'v1.0.0', x:310, y:110, d:'Predicts how long until the watering start threshold is reached (p10 / p50 / p90 minutes).', hk:'ai' },
    { id:'mf', t:'Moisture forecast', s:'no-irrigation · v1.0.0', x:310, y:340, d:'Forecasts moisture if the pump stays off.', hk:'ai' },
    { id:'rec', t:'Recommendation engine', s:'rule-based policy', x:560, y:225, d:'Turns predictions into a recommendation with a reliability rating. Prototype trained on simulator data, not validated in real fields.', hk:'ai' },
    { id:'out', t:'Dashboard + alerts', s:'AI notices', x:810, y:225, d:'Shown in the dashboard AI section. AI never controls the pump by itself; Auto/Manual are rule-based.' } ],
    edges: [['feat','tts','inputs'],['feat','mf','inputs'],['tts','rec','time to start'],['mf','rec','forecast'],['rec','out','advice']] },
};
const tone = k => { const d = healthDots().find(x => x.key === k); return d ? d.tone : 'unk'; };
const nodeTone = (gid, n) => { const s = state.health; if (state.reachable === false || !s) return 'unk'; if (gid === 'hardware') return tone('hardware'); if (n.hk === 'mqtt') return tone('mqtt'); if (n.hk === 'database') return tone('database'); if (n.hk === 'ai') return tone('ai'); if (n.hk) { const c = s.components && s.components[n.hk]; return c ? ({ up:'ok', degraded:'warn', down:'bad', unknown:'unk' }[c.status] || 'unk') : 'unk'; } return state.reachable ? 'ok' : 'unk'; };
const COL = { ok: '#3b8f5b', warn: '#d99a1e', bad: '#c8402f', unk: '#8a958e' };
const S = (n, a = {}, ...k) => { const e = document.createElementNS(NS, n); for (const [x, v] of Object.entries(a)) e.setAttribute(x, v); k.flat().forEach(c => e.append(c.nodeType ? c : document.createTextNode(c))); return e; };

export async function mount({ params }){
  const shell = buildShell('structure'); let view = 'top', sel = null, showAll = false;
  const canvas = h('div', { class: 'canvas' }), panelHost = h('div', { style: { marginTop: '14px' } }), crumbs = h('div', { class: 'toolbar' });
  function paint(){
    crumbs.replaceChildren(...(view === 'top' ? [h('span', { class: 'chip lime' }, 'System overview')] : [h('button', { class: 'btn sm', onclick: () => { view = 'top'; sel = null; paint(); } }, icon('back', 15), 'All parts'), h('span', { class: 'chip' }, G[view].label),
      h('label', { style: { display: 'flex', alignItems: 'center', gap: '8px', marginLeft: 'auto', fontSize: '14px' } }, 'Show all links', h('button', { class: 'switch', role: 'switch', 'aria-checked': String(showAll), onclick: () => { showAll = !showAll; paint(); } }))]));
    const svg = view === 'top' ? top() : inside(view); svg.classList.add('page-enter'); canvas.replaceChildren(svg); panelHost.replaceChildren(sel ? sidePanel() : null);
  }
  function arrowDefs(){ return S('defs', {}, S('marker', { id: 'ar', viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' }, S('path', { d: 'M0 0L10 5L0 10z', fill: '#8d9a90' }))); }
  function top(){
    const svg = S('svg', { viewBox: '0 0 900 420', role: 'group', 'aria-label': 'System overview: Hardware, AI, Software' }, arrowDefs());
    const P = { hardware: [60, 150], software: [330, 150], ai: [600, 150] };
    const link = (a, b, label, y) => { const x1 = P[a][0] + (P[a][0] < P[b][0] ? 240 : 0), x2 = P[b][0] + (P[a][0] < P[b][0] ? 0 : 240); svg.append(S('path', { class: 'edge', d: `M${x1} ${y}L${x2} ${y}`, 'marker-end': 'url(#ar)' }), S('text', { x: (x1 + x2) / 2, y: y - 6, 'text-anchor': 'middle', 'font-size': 12, fill: '#44564c' }, label)); };
    link('hardware', 'software', 'telemetry (MQTT)', 190); link('software', 'hardware', 'pump commands', 250); link('software', 'ai', 'readings', 190); link('ai', 'software', 'recommendations', 250);
    Object.entries(G).forEach(([id, g]) => { const [x, y] = P[id]; const t = nodeTone(id, { hk: g.health }); const n = S('g', { class: 'node', tabindex: 0, role: 'button', 'aria-label': `${g.label}, ${g.sub}. Open the interior.`, transform: `translate(${x},${y})` },
      S('rect', { class: 'bx', width: 240, height: 130, rx: 20 }), S('rect', { class: 'stripe', x: 0, y: 24, width: 6, height: 82, rx: 3 }), S('text', { x: 28, y: 58, 'font-size': 22, 'font-weight': 700, fill: '#10211a' }, g.label), S('text', { x: 28, y: 82, 'font-size': 13, fill: '#6f7f75' }, g.sub), S('text', { x: 28, y: 110, 'font-size': 12, fill: '#6f7f75' }, g.nodes.length + ' parts · click to open'), S('circle', { cx: 212, cy: 28, r: 7, fill: COL[t] }));
      const open = () => { view = id; sel = null; paint(); }; n.addEventListener('click', open); n.addEventListener('keydown', e => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), open())); svg.append(n); });
    const ts = telemetryStatus(); svg.append(S('text', { x: 450, y: 395, 'text-anchor': 'middle', 'font-size': 13, fill: '#44564c' }, 'Data link: ' + ts.label + ' · dots show the health the backend reports'));
    return svg;
  }
  function inside(id){
    const g = G[id], byId = Object.fromEntries(g.nodes.map(n => [n.id, n])), W = 900, H = id === 'software' ? 520 : id === 'ai' ? 480 : 520;
    const svg = S('svg', { viewBox: `0 0 ${W} ${H}`, role: 'group', 'aria-label': g.label + ' interior' }, arrowDefs());
    svg.append(S('rect', { class: 'group-box', x: 20, y: 20, width: W - 40, height: H - 40, rx: 26 }), S('text', { x: 44, y: 52, 'font-size': 15, 'font-weight': 700, fill: '#44564c' }, g.label.toUpperCase()));
    const w = 200, hh = 84; const ctr = n => [n.x + w / 2, n.y + hh / 2];
    const edgeEls = g.edges.map(([a, b, lab]) => { const A = ctr(byId[a]), B = ctr(byId[b]); const dx = B[0] - A[0], dy = B[1] - A[1]; const k = Math.min(w / 2 / (Math.abs(dx) || 1e-6), hh / 2 / (Math.abs(dy) || 1e-6)); const x1 = A[0] + dx * k, y1 = A[1] + dy * k, x2 = B[0] - dx * k, y2 = B[1] - dy * k;
      const on = sel && (sel === a || sel === b); const cls = 'edge' + (on ? ' hl' : (sel && !showAll ? ' dim' : '')); const path = S('path', { class: cls, d: `M${x1} ${y1}L${x2} ${y2}`, 'marker-end': 'url(#ar)' }); const tx = S('text', { x: (x1 + x2) / 2, y: (y1 + y2) / 2 - 6, 'text-anchor': 'middle', 'font-size': 11.5, fill: '#44564c', opacity: (sel && !on && !showAll) ? .25 : 1 }, lab); return [path, tx]; });
    svg.append(...edgeEls.flat());
    g.nodes.forEach(n => { const t = nodeTone(id, n); const el = S('g', { class: 'node' + (sel === n.id ? ' sel' : ''), tabindex: 0, role: 'button', 'aria-label': `${n.t}, ${n.s}`, 'aria-pressed': String(sel === n.id), transform: `translate(${n.x},${n.y})` },
      S('rect', { class: 'bx', width: w, height: hh, rx: 14 }), S('rect', { class: 'stripe', x: 0, y: 12, width: 5, height: hh - 24, rx: 2.5 }), S('text', { x: 20, y: 36, 'font-size': 15, 'font-weight': 650, fill: '#10211a' }, n.t), S('text', { x: 20, y: 58, 'font-size': 12, fill: '#6f7f75' }, n.s), S('circle', { cx: w - 18, cy: 18, r: 6, fill: COL[t] }));
      const pick = () => { sel = sel === n.id ? null : n.id; paint(); }; el.addEventListener('click', pick); el.addEventListener('keydown', e => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), pick())); svg.append(el); });
    return svg;
  }
  function sidePanel(){
    const g = G[view], n = g.nodes.find(x => x.id === sel); if (!n) return h('div'); const t = nodeTone(view, n);
    const links = g.edges.filter(e => e[0] === n.id || e[1] === n.id).map(e => { const o = g.nodes.find(x => x.id === (e[0] === n.id ? e[1] : e[0])); return (e[0] === n.id ? '→ ' : '← ') + o.t + ' (' + e[2] + ')'; });
    return h('aside', { class: 'card side-panel page-enter' }, h('h2', {}, h('span', {}, n.t), h('button', { class: 'icon-btn', style: { width: '28px', height: '28px', color: 'var(--ink)' }, 'aria-label': 'Close details', onclick: () => { sel = null; paint(); } }, icon('x', 16))),
      h('div', { style: { marginBottom: '8px' } }, h('span', { class: 'chip ' + ({ ok: 'ok', warn: 'warn', bad: 'bad', unk: 'mute' }[t]) }, { ok: 'Healthy', warn: 'Degraded', bad: 'Down', unk: 'Not verified' }[t])), h('p', { style: { margin: '0 0 10px', fontSize: '14px', color: 'var(--ink-2)' } }, n.d), h('div', { class: 'note', style: { whiteSpace: 'pre-line' } }, links.join('\n')));
  }
  shell.content.append(h('div', { class: 'page-head' }, h('h1', {}, 'System structure'), h('p', {}, 'Hardware, AI and software. Open a part to see how its components connect. Health dots come from the backend; “not verified” means it has not reported.')), crumbs, canvas, panelHost);
  const unsub = subscribe(() => { if (!canvas.matches(':hover')) paint(); }); paint();
  if (params.open && G[params.open]) { view = params.open; paint(); }
  return { el: shell.root, name: 'structure', destroy(){ unsub(); shell.destroy(); } };
}
