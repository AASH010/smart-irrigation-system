import { h } from '../ui.js';
import { cap, state, subscribe, healthDots, telemetryStatus, ageSeconds, fmtAge } from '../store.js';
import { buildShell } from '../shell.js';
import { createViewport } from '../three-scenes.js';
const TABS = [ { id: 'ai', label: 'AI', kind: 'neural', ghost: 'NEURAL NET', name: 'Procedural 3D neural network' }, { id: 'hardware', label: 'Hardware', kind: 'esp32', ghost: 'ESP32', name: 'ESP32 board' },
  { id: 'mqtt', label: 'MQTT', kind: 'mqtt', ghost: 'MQTT', name: 'MQTT broker / network gateway' }, { id: 'database', label: 'Database', kind: 'database', ghost: 'DATABASE', name: 'Database server' } ];
const flat = (o, p = '') => Object.entries(o || {}).flatMap(([k, v]) => v && typeof v === 'object' && !Array.isArray(v) ? flat(v, cap(k) + ' · ') : [[p + cap(k), Array.isArray(v) ? v.join(', ') : v === null ? '—' : String(v)]]);
export async function mount({ params }){
  const shell = buildShell('health'); let tab = TABS.find(t => t.id === params.tab) ? params.tab : 'hardware', vp = null;
  const tabsEl = h('div', { class: 'tabs', role: 'tablist', 'aria-label': 'Systems' }); const stage = h('div', { class: 'health-stage' }); const vpHost = h('div'), info = h('div', { class: 'card' });
  stage.append(vpHost, info);
  function mkVp(){ vp && vp.destroy(); const t = TABS.find(x => x.id === tab); const d = healthDots().find(x => x.key === tab); vp = createViewport({ kind: t.kind, ghost: t.ghost, tone: d.tone, fallbackImg: tab === 'hardware' ? 'assets/wiring_diagram.png' : null, fallbackNote: t.name }); vpHost.replaceChildren(vp.el); }
  function details(){
    const d = healthDots().find(x => x.key === tab), hl = state.health, rows = []; let extra = null;
    if (hl) { const s = hl.services || {}, c = hl.components || {};
      if (tab === 'hardware') { const o = s.devices; if (o) rows.push(...flat(o.details), ...(o.error ? [['Problem', o.error]] : [])); const ts = telemetryStatus(); rows.push(['Last reading', state.latest ? fmtAge(ageSeconds(state.latest.timestamp)) : 'none'], ['Data link', ts.label]); if (state.pump) rows.push(['Pump mode reported', state.pump.device_operating_mode || 'not reported'], ['Pump confirmation', cap(state.pump.confirmation)]); if (c.actuator) rows.push(['Actuator', cap(c.actuator.status)]); }
      if (tab === 'mqtt') { const o = s.mqtt_broker; if (o) { rows.push(['Latency', o.latency_ms != null ? o.latency_ms + ' ms' : '—'], ...flat(o.details), ...(o.error ? [['Problem', o.error]] : [])); } if (c.subscriber) rows.push(['Subscriber', cap(c.subscriber.status)], ...flat(c.subscriber.detail, 'Subscriber · ')); }
      if (tab === 'database') { const o = s.database; if (o) rows.push(['Latency', o.latency_ms != null ? o.latency_ms + ' ms' : '—'], ...flat(o.details), ...(o.error ? [['Problem', o.error]] : [])); ['raw_database', 'event_log', 'invalid_processor', 'failed_recovery'].forEach(k => c[k] && rows.push([cap(k), cap(c[k].status)])); }
      if (tab === 'ai') { const o = c.ai; if (o) rows.push(...flat(o.detail), ...(o.error ? [['Note', o.error]] : [])); const a = state.aiStatus; if (a) { rows.push(['Model loaded', a.available ? 'Yes' : 'No']); if (a.degraded_reason) rows.push(['Degraded reason', a.degraded_reason]); extra = a.data_source_note; } } }
    info.replaceChildren(h('h2', {}, h('span', {}, TABS.find(t => t.id === tab).label + ' health'), h('span', { class: 'chip ' + ({ ok: 'ok', warn: 'warn', bad: 'bad', unk: 'mute' }[d.tone]) }, h('span', { class: 'dot ' + (d.tone === 'unk' ? '' : d.tone) }), d.label)),
      state.reachable === false ? h('div', { class: 'errbox' }, h('div', { class: 'big' }, 'Backend unreachable'), h('div', {}, state.healthErr || '')) : !hl ? h('div', { class: 'skeleton', style: { height: '120px' } }) : rows.length ? h('dl', { class: 'kvlist' }, rows.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])) : h('div', { class: 'empty' }, h('div', { class: 'big' }, 'Not verified'), h('div', {}, 'The backend has not reported anything for this system yet.')),
      extra ? h('p', { class: 'note', style: { marginTop: '12px' } }, extra) : null, h('p', { class: 'note', style: { marginTop: '12px' } }, 'Colour reflects the backend’s own report: green = up, amber = degraded, red = down, grey = not verified.'));
  }
  function paintTabs(){ tabsEl.replaceChildren(...TABS.map(t => { const d = healthDots().find(x => x.key === t.id); return h('button', { role: 'tab', 'aria-selected': String(tab === t.id), onclick: () => { if (tab === t.id) return; tab = t.id; paintTabs(); mkVp(); details(); history.replaceState(null, '', '#/health?tab=' + tab); } }, h('span', { class: 'dot ' + (d.tone === 'unk' ? '' : d.tone), style: { display: 'inline-block', marginRight: '8px' } }), t.label); })); }
  const unsub = subscribe(() => { paintTabs(); details(); vp && vp.setTone(healthDots().find(x => x.key === tab).tone); });
  shell.content.append(h('div', { class: 'page-head' }, h('h1', {}, 'System health'), h('p', {}, 'AI, hardware, MQTT and database — each with its own model.')), tabsEl, stage);
  paintTabs(); mkVp(); details();
  return { el: shell.root, name: 'health', destroy(){ unsub(); vp && vp.destroy(); shell.destroy(); } };
}
