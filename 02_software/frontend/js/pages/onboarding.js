import { h, icon } from '../ui.js';
import { api } from '../api.js';
import { navigate } from '../router.js';
import { LS, getApiBase, getToken } from '../config.js';
import { start, refresh, state } from '../store.js';
import { createViewport } from '../three-scenes.js';
import { createSettings } from '../settingsform.js';
// Stage 1: one-click hardware check. The backend has NO "activate hardware" endpoint, so this verifies the real chain
// (API → database → MQTT → ESP32 telemetry → pump controller) and never sends a pump command. Stage 2: the shared settings system.
export async function mount({ params }){
  start(); const returning = !!localStorage.getItem(LS.onboarded); let stage = 1, settings = null, vp = null;
  const body = h('div', { class: 'ob-body' }); const stepsEl = h('div', { class: 'steps' });
  const paintSteps = () => stepsEl.replaceChildren(...[['Hardware', 1], ['Settings', 2]].map(([t, n]) => h('div', { class: 'step ' + (stage === n ? 'cur' : stage > n ? 'done' : '') }, h('i', {}, stage > n ? icon('check', 13) : String(n)), t)));
  const el = h('div', { class: 'ob app-light' }, h('header', { class: 'ob-top' }, h('img', { src: 'assets/AeroSoil_Logo_transparent.png', alt: 'AeroSoil' }), stepsEl,
    returning ? h('button', { class: 'btn sm', style: { marginLeft: '14px' }, onclick: () => leave() }, 'Skip') : null), body);
  function leave(){ el.classList.add('page-leave'); setTimeout(() => navigate('/dashboard'), 200); }
  function hardwareStage(){
    stage = 1; paintSteps(); vp && vp.destroy(); vp = createViewport({ kind: 'esp32', ghost: 'ESP32', tone: 'unk', fallbackImg: 'assets/wiring_diagram.png', fallbackNote: 'ESP32 station' });
    const result = h('div', { 'aria-live': 'polite' }); const btn = h('button', { class: 'btn lime', style: { minHeight: '48px', fontSize: '16px' }, onclick: run }, icon('drop', 18), 'Activate hardware');
    body.replaceChildren(h('div', { class: 'hw-stage' }, vp.el, h('div', { class: 'card' }, h('h2', {}, 'Step 1 · Hardware'), h('p', { style: { margin: '0 0 14px', color: 'var(--ink-2)' } }, 'One click checks the whole chain — no terminal needed. Nothing is sent to the pump.'),
      h('ul', { class: 'stat-list' }, [['Backend API', 'Reachable and accepts your credentials'], ['Database', 'Telemetry storage is up'], ['MQTT broker', 'The broker the ESP32 publishes to'], ['ESP32 station', 'Recent telemetry from the device']].map(([t, d]) => h('li', {}, h('span', { class: 'dot', style: { marginTop: '6px' } }), h('div', {}, h('div', { class: 't' }, t), h('div', { class: 'd' }, d))))), h('div', { style: { marginTop: '16px' } }, btn), result)));
    async function run(){
      btn.disabled = true; btn.replaceChildren(h('span', { class: 'spinner' }), ' Checking…'); vp.setTone('warn'); result.replaceChildren();
      const [hr, lt, ps] = await Promise.all([api.health(), api.latest(), api.pumpStatus()]); await refresh();
      const issues = []; const sv = hr.data && hr.data.services;
      if (hr.network) issues.push({ t: 'The backend is not reachable', d: hr.error, fix: 'conn' });
      else if (hr.status === 401 || ps.status === 401) issues.push({ t: 'The backend needs an API token', d: 'It answered 401 Unauthorized.', fix: 'token' });
      else if (!sv) issues.push({ t: 'The backend gave an unexpected answer', d: hr.error || 'No health data.' });
      else {
        if (sv.database.status !== 'up') issues.push({ t: 'The database is down', d: sv.database.error || 'The telemetry database cannot be read.' });
        if (sv.mqtt_broker.status !== 'up') issues.push({ t: 'The MQTT broker is not reachable', d: sv.mqtt_broker.error || 'Start the broker (default: localhost:1883).' });
        if (sv.devices.status !== 'up') issues.push({ t: 'No ESP32 is publishing', d: (sv.devices.error || 'No recent telemetry.') + ' Power the board, check Wi-Fi and the MQTT address in its firmware config.' });
        else if (lt.ok && !(lt.data && lt.data.data)) issues.push({ t: 'No readings stored yet', d: 'The device is online but nothing has been saved.' });
      }
      btn.disabled = false; btn.replaceChildren(icon('refresh', 18), issues.length ? ' Check again' : ' Activate hardware');
      if (issues.length) { vp.setTone('bad'); result.replaceChildren(h('div', { class: 'issue', role: 'alert' }, h('h3', {}, issues[0].t), h('div', { class: 'note', style: { color: 'var(--ink-2)' } }, issues[0].d), issues.length > 1 ? h('ul', {}, issues.slice(1).map(i => h('li', {}, i.t + ' — ' + i.d))) : null, issues[0].fix ? fixForm(issues[0].fix) : null)); return; }
      vp.setTone('ok'); const mode = ps.data && ps.data.device_operating_mode;
      result.replaceChildren(h('div', { class: 'okbox', role: 'status' }, h('b', {}, '✓ Connected'), h('div', { class: 'note', style: { color: 'var(--ink-2)' } }, 'API, database, MQTT and the ESP32 all report in.' + (mode ? ' Pump mode reported by the device: ' + mode + '.' : ''))));
      setTimeout(settingsStage, 1300);
    }
    function fixForm(kind){ const inp = h('input', { class: 'inp', style: { width: '100%', marginTop: '10px' }, type: kind === 'token' ? 'password' : 'text', value: kind === 'token' ? getToken() : getApiBase(), 'aria-label': kind === 'token' ? 'API token' : 'API address' });
      return h('div', {}, inp, h('button', { class: 'btn sm primary', style: { marginTop: '8px' }, onclick: () => { localStorage.setItem(kind === 'token' ? LS.token : LS.api, inp.value.trim().replace(/\/+$/, '')); run(); } }, 'Save and check again')); }
  }
  function settingsStage(){
    stage = 2; paintSteps(); vp && vp.destroy(); vp = null; settings && settings.destroy();
    settings = createSettings({ mode: 'onboarding', onSaved: () => { localStorage.setItem(LS.onboarded, '1'); const d = h('div', { class: 'okbox', role: 'status' }, '✓ All set. Opening your dashboard…'); body.prepend(d); setTimeout(leave, 900); } });
    body.replaceChildren(h('div', { class: 'page-head' }, h('h1', {}, 'Step 2 · Your plant and pump'), h('p', {}, 'Tell AeroSoil what you grow and how the pump may run. Required fields are validated before saving.')), settings.catbar, settings.root, settings.bar);
  }
  hardwareStage();
  return { el, name: 'onboarding', destroy(){ vp && vp.destroy(); settings && settings.destroy(); } };
}
