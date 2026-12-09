import { h, icon, fmt, confirmDialog, toast } from '../ui.js';
import { state, subscribe, mode, telemetryStatus, ageSeconds, fmtAge, refresh, cap } from '../store.js';
import { api } from '../api.js';
import { buildShell, switchMode } from '../shell.js';
import { drawMoisture } from '../charts.js';

const SENSORS = [ // names/units come from the backend telemetry schema v2 (api/routes/telemetry_routes.py)
  { k:'soil_moisture_pct', lab:'Soil moisture', unit:'%', d:1 }, { k:'soil_temperature_c', lab:'Soil temperature', unit:'°C', d:1 }, { k:'soil_ec_us_cm', lab:'Electrical conductivity', unit:'µS/cm', d:0 },
  { k:'soil_ph', lab:'Soil pH', unit:'', d:2 }, { k:'nitrogen_mg_kg', lab:'Nitrogen (N)', unit:'mg/kg', d:0 }, { k:'phosphorus_mg_kg', lab:'Phosphorus (P)', unit:'mg/kg', d:0 }, { k:'potassium_mg_kg', lab:'Potassium (K)', unit:'mg/kg', d:0 },
];
export async function mount(){
  const shell = buildShell('dashboard');
  const pumpCard = h('section', { class: 'card pump c-pump', 'aria-labelledby': 'pump-h' });
  const sensCard = h('section', { class: 'card c-sens', 'aria-labelledby': 'sens-h' });
  const aiCard = h('section', { class: 'card dark c-ai', 'aria-labelledby': 'ai-h' });
  const moistCard = h('section', { class: 'card c-moist', 'aria-labelledby': 'm-h', style: { borderTop: '4px solid var(--lime)' } });
  const banner = h('div');
  shell.content.append(banner, h('div', { class: 'grid dash' }, pumpCard, sensCard, aiCard, moistCard));
  let block = null, histKey = '', range = 100, pollTok = 0;

  async function sendPump(on){
    const ok = await confirmDialog({ title: on ? 'Turn the pump ON?' : 'Turn the pump OFF?', body: on ? 'The backend checks mode, safety limits and sensor freshness first. It may refuse the command.' : 'The pump will be asked to stop.', confirmLabel: on ? 'Turn on' : 'Turn off' });
    if (!ok) return;
    const r = await api.pumpCommand(on, 'dashboard', 'ui-' + Date.now() + '-' + Math.random().toString(36).slice(2, 8));
    const b = r.data && (r.data.response_block || (r.data.result && { command_status: r.data.result.status, message: r.data.result.reason }));
    if (b) block = b; else { block = { command_status: 'FAILED', message: r.error }; }
    paintPump();
    const id = r.data && r.data.result && r.data.result.command_id; const tok = ++pollTok;
    if (id && b && b.command_status === 'PENDING') for (let i = 0; i < 24 && tok === pollTok; i++) {
      await new Promise(res => setTimeout(res, 1500)); const c = await api.pumpCommandGet(id);
      if (c.ok && c.data && c.data.response_block) { block = c.data.response_block; paintPump(); if (block.command_status !== 'PENDING') break; }
    }
    refresh('pump', 'latest');
  }
  async function estop(clear){
    const ok = await confirmDialog({ title: clear ? 'Clear the emergency stop?' : 'Emergency stop?', body: clear ? 'This does not start the pump. It only allows ON requests again.' : 'The pump is turned OFF and every ON request is blocked until you clear the stop.', confirmLabel: clear ? 'Clear stop' : 'Emergency stop', danger: !clear });
    if (!ok) return; const r = clear ? await api.emergencyClear() : await api.emergencyStop('dashboard');
    toast(r.ok ? (clear ? 'Emergency stop cleared.' : 'Emergency stop sent.') : r.error, r.ok ? 'ok' : 'bad'); refresh('pump', 'settings');
  }
  function paintPump(){
    const p = state.pump, m = mode(); pumpCard.className = 'card pump c-pump' + (m ? ' m-' + m : '');
    const head = h('h2', { id: 'pump-h' }, h('span', {}, 'Pump controller'), p && p.device_operating_mode ? h('span', { class: 'sim-badge', title: 'Operating mode reported by the ESP32' }, String(p.device_operating_mode).toUpperCase()) : h('span', { class: 'sim-badge', title: 'The device has not reported its operating mode' }, 'MODE ?'));
    if (!p) { pumpCard.replaceChildren(head, state.pumpErr ? h('div', { class: 'note' }, state.pumpErr) : h('div', { class: 'skeleton', style: { height: '120px' } })); return; }
    const rep = p.reported_state, conf = p.is_confirmed;
    const label = rep == null ? 'Unknown' : (rep ? 'ON' : 'OFF');
    const modeLabel = { auto: 'Auto — the backend decides', manual: 'Manual — you decide', assist: 'Manual + Assist — the backend steps in after the grace time', emergency: 'Emergency stop active' }[m] || '';
    const dl = h('dl', { class: 'kv' },
      h('dt', {}, 'Commanded'), h('dd', {}, p.commanded_state == null ? '—' : p.commanded_state ? 'ON' : 'OFF'),
      h('dt', {}, 'Reported by device'), h('dd', {}, rep == null ? 'no report' : rep ? 'ON' : 'OFF'),
      h('dt', {}, 'Confirmation'), h('dd', {}, cap(p.confirmation)),
      h('dt', {}, 'Controller'), h('dd', {}, cap(p.controller_status)),
      p.running_for_s != null ? [h('dt', {}, 'Running for'), h('dd', {}, Math.round(p.running_for_s) + ' s')] : null,
      p.remaining_runtime_s != null ? [h('dt', {}, 'Max runtime left'), h('dd', {}, Math.round(p.remaining_runtime_s) + ' s')] : null,
      p.cooldown_remaining_s ? [h('dt', {}, 'Cool-down'), h('dd', {}, Math.round(p.cooldown_remaining_s) + ' s')] : null);
    const blk = block ? h('div', { class: 'note', role: 'status', style: { marginTop: '8px' } }, h('b', {}, block.command_status + ' '), block.message || '') : null;
    pumpCard.replaceChildren(head, h('div', { class: 'state' }, label, conf ? '' : (rep == null ? '' : h('small', { style: { fontSize: '13px', fontWeight: 500, marginLeft: '8px', opacity: .75 } }, 'unconfirmed'))),
      h('div', { class: 'note' }, modeLabel), dl, blk,
      h('div', { class: 'row' },
        h('button', { class: 'btn lime', disabled: p.emergency_stop_active || rep === true, onclick: () => sendPump(true) }, icon('drop', 18), 'Turn on'),
        h('button', { class: 'btn', disabled: rep === false && p.commanded_state === false, onclick: () => sendPump(false) }, 'Turn off'),
        p.emergency_stop_active ? h('button', { class: 'btn', onclick: () => estop(true) }, 'Clear stop') : h('button', { class: 'btn danger', onclick: () => estop(false) }, icon('stop', 16), 'Emergency stop')),
      state.pumpErr ? h('div', { class: 'note', style: { marginTop: '8px' } }, 'Last refresh failed: ' + state.pumpErr) : null);
  }
  function paintSensors(){
    const t = telemetryStatus(), l = state.latest, s = l && l.sensors;
    const live = h('span', { class: 'live ' + (t.key === 'live' ? '' : t.key === 'stale' ? 'stale' : 'off') }, h('span', { class: 'dot ' + (t.key === 'live' ? 'ok pulse' : t.key === 'stale' ? 'warn' : 'bad') }), t.label);
    const prof = state.profile && state.profile.profile;
    const cells = SENSORS.map(x => {
      const v = s ? s[x.k] : null, na = v == null;
      let cp = na ? (state.latest === null && state.latestErr == null ? 'no data' : 'unavailable') : (l ? fmtAge(ageSeconds(l.timestamp)) : '');
      if (x.k === 'soil_moisture_pct' && !na && prof) cp = v <= prof.moisture_start_pct ? 'at/below start ' + prof.moisture_start_pct + ' %' : v >= prof.moisture_stop_pct ? 'at/above stop ' + prof.moisture_stop_pct + ' %' : 'between thresholds';
      return h('div', { class: 'sens' + (na ? ' na' : '') }, h('div', { class: 'lab' }, x.lab), h('div', { class: 'val' }, na ? '—' : fmt(v, x.d), na || !x.unit ? '' : h('small', {}, x.unit)), h('div', { class: 'cap' }, cp));
    });
    sensCard.replaceChildren(h('h2', { id: 'sens-h' }, h('span', {}, 'Live sensors'), live), state.latest === undefined && !state.latestErr ? h('div', { class: 'skeleton', style: { height: '140px' } }) : h('div', { class: 'sens-grid' }, cells),
      state.latestErr ? h('div', { class: 'note', style: { marginTop: '10px' } }, state.latestErr) : null, !l && !state.latestErr && state.reachable ? h('div', { class: 'note', style: { marginTop: '10px' } }, 'No telemetry has been stored yet. Readings appear here as soon as the ESP32 (or the simulator) publishes.') : null);
  }
  function paintAI(){
    const f = state.aiForecast, st = state.aiStatus; const kids = [h('h2', { id: 'ai-h' }, h('span', {}, 'AI assistant'), st ? h('span', { class: 'chip ' + (st.available ? 'lime' : 'mute') }, st.available ? 'Model loaded' : 'Model not loaded') : null)];
    if (!f && state.aiErr) kids.push(h('div', { class: 'ai-sentence' }, 'AI status unavailable.'), h('div', { class: 'note' }, state.aiErr));
    else if (!f) kids.push(h('div', { class: 'skeleton', style: { height: '90px', opacity: .3 } }));
    else if (f.ai_enabled === false) kids.push(h('div', { class: 'ai-sentence' }, 'The AI is turned off.'), h('div', { class: 'note' }, 'Turn it on in Settings → AI. Rule-based Auto and Manual control keep working without it.'));
    else if (!f.forecast) kids.push(h('div', { class: 'ai-sentence' }, 'No assessment yet.'), h('div', { class: 'note' }, f.message || 'Waiting for enough valid readings.'));
    else {
      const rec = f.forecast.recommendation || {}; const tts = rec.time_to_start;
      kids.push(h('div', { class: 'ai-sentence' }, rec.reason || cap(rec.type)),
        h('div', { style: { display: 'flex', gap: '8px', flexWrap: 'wrap', marginBottom: '10px' } }, h('span', { class: 'chip ' + (rec.is_actual_event ? 'lime' : 'mute') }, cap(rec.type)), h('span', { class: 'chip ' + (rec.reliability === 'OK' ? 'ok' : 'warn') }, 'Reliability ' + (rec.reliability || '—'))),
        tts ? h('dl', { class: 'kvlist', style: { color: 'var(--cream)' } }, h('dt', {}, 'Time to start (median)'), h('dd', {}, Math.round(tts.p50_min) + ' min'), h('dt', {}, 'Range (p10–p90)'), h('dd', {}, Math.round(tts.p10_min) + '–' + Math.round(tts.p90_min) + ' min')) : null,
        (rec.reliability_notes || []).length ? h('div', { class: 'note' }, rec.reliability_notes.join(' · ')) : null,
        h('div', { class: 'note', style: { marginTop: '10px' } }, f.forecast.ai_status === 'ok' || !f.forecast.ai_status ? '' : 'AI status: ' + f.forecast.ai_status + (f.forecast.ai_reason ? ' (' + f.forecast.ai_reason + ')' : '')),
        h('div', { class: 'note' }, (rec.prototype_notice || '')));
      // AI notifications: same system as backend notifications, shown here (Scenario 4.png)
      const ai = state.alerts.filter(a => a.category === 'notice' && /^AI_/.test(a.type));
      ai.forEach(a => kids.push(h('div', { class: 'pop info', style: { marginTop: '10px', animation: 'none', color: 'var(--ink)' } }, h('b', {}, cap(a.type)), h('div', { class: 'note', style: { color: 'var(--ink-2)' } }, a.message || ''))));
    }
    aiCard.replaceChildren(...kids);
  }
  function paintMoist(){
    const hist = state.history.filter(r => r.sensors && r.sensors.soil_moisture_pct != null).slice(-range);
    const key = hist.length + ':' + (hist.length ? hist[hist.length - 1].timestamp : '') + ':' + range + ':' + (state.profile && state.profile.profile ? state.profile.profile.version : '');
    if (key === histKey) return; histKey = key;
    const prof = state.profile && state.profile.profile;
    const seg = h('div', { class: 'seg-t', role: 'group', 'aria-label': 'History length' }, [[25, 'Last 25'], [50, 'Last 50'], [100, 'Last 100']].map(([n, t]) => h('button', { 'aria-pressed': String(range === n), onclick: () => { range = n; histKey = ''; paintMoist(); } }, t)));
    moistCard.replaceChildren(h('h2', { id: 'm-h' }, h('span', {}, 'Soil moisture'), seg),
      hist.length < 2 ? h('div', { class: 'empty' }, h('div', { class: 'big' }, state.reachable === false ? 'Backend unreachable' : 'Not enough readings yet'), h('div', {}, 'The moisture trend appears after at least two stored readings.')) : drawMoisture(hist, prof ? { start: prof.moisture_start_pct, stop: prof.moisture_stop_pct } : null),
      h('div', { class: 'note' }, prof ? 'Dashed lines: start ' + prof.moisture_start_pct + ' % and stop ' + prof.moisture_stop_pct + ' % from the active plant profile.' : 'No plant profile saved — thresholds cannot be drawn.'));
  }
  function paintBanner(){
    if (state.reachable === false) banner.replaceChildren(h('div', { class: 'card alert-bad', style: { marginBottom: '16px' }, role: 'alert' }, h('b', {}, 'Backend unreachable. '), state.healthErr || 'Check that the API is running and the address in Settings → Connection is right. Values below are the last ones received, if any.'));
    else if (state.settings && !state.profile?.complete && state.profile !== undefined) banner.replaceChildren(h('div', { class: 'card alert-warn', style: { marginBottom: '16px' } }, h('b', {}, 'No plant profile yet. '), 'Auto mode and pump ON are refused by the backend until one exists. ', h('a', { href: '#/settings', style: { fontWeight: 600 } }, 'Create it in Settings')));
    else banner.replaceChildren();
  }
  const paint = () => { paintBanner(); paintPump(); paintSensors(); paintAI(); paintMoist(); };
  const unsub = subscribe(paint); paint();
  return { el: shell.root, name: 'dashboard', destroy(){ unsub(); shell.destroy(); pollTok++; } };
}
