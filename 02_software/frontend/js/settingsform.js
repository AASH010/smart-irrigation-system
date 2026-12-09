// ONE settings system, used by Settings and by Onboarding stage 2 (Scenario 3.png / 8.png): categories, a top category bar that
// scrolls (and shakes when you are already there), native controls, validation, saved/unsaved state, confirmation dialogs.
// Every backed field maps to a REAL route: PATCH /api/settings/mode, PATCH /api/settings, PUT /api/plant/profile.
import { h, icon, confirmDialog, toast } from './ui.js';
import { api } from './api.js';
import { state, refresh, cap } from './store.js';
import { getApiBase, getToken, DEFAULTS, LS } from './config.js';

const PROFILE_FIELDS = ['name','plant_type','growth_stage','soil_type','growing_context','notes','moisture_start_pct','moisture_stop_pct','sensor_freshness_s','max_runtime_s','min_off_s','manual_assist_start_grace_s','manual_assist_stop_grace_s','daily_cap_s'];
const NUM = new Set(['moisture_start_pct','moisture_stop_pct','sensor_freshness_s','max_runtime_s','min_off_s','manual_assist_start_grace_s','manual_assist_stop_grace_s','daily_cap_s']);
const MAXT = 86400;

export function createSettings({ mode = 'page', onSaved } = {}){
  const saved = { profile: {}, control: { mode: 'MANUAL', assist: false }, ai: { on: false, early: false }, conn: { base: getApiBase(), token: getToken() } };
  let cur = null; const errors = {}; const fieldEls = {}; let loaded = false, saving = false, daily = false;
  const root = h('div', { class: 'settings' });
  const cats = [ { id:'control', label:'Control' }, { id:'plant', label:'Plant profile' }, { id:'pump', label:'Pump safety' }, { id:'ai', label:'AI' }, { id:'conn', label:'Connection' } ];
  const catbar = h('div', { class: 'catbar', role: 'tablist', 'aria-label': 'Settings categories' });
  const secs = {}; let activeCat = 'control';
  const status = h('span', { class: 'grow', role: 'status' }, 'Loading…');
  const bSave = h('button', { class: 'btn lime', onclick: () => save() }, mode === 'onboarding' ? 'Save and continue' : 'Save changes');
  const bReset = h('button', { class: 'btn', onclick: () => { cur = clone(saved); Object.keys(errors).forEach(k => delete errors[k]); render(); } }, 'Reset');
  const bDef = h('button', { class: 'btn', onclick: restoreDefaults }, 'Restore defaults');
  const bar = h('div', { class: 'savebar clean' }, status, bReset, mode === 'page' ? bDef : null, bSave);
  const clone = o => JSON.parse(JSON.stringify(o));

  function fromServer(){
    const s = state.settings, p = state.profile && state.profile.profile;
    saved.control = { mode: s ? s.mode : 'MANUAL', assist: !!(s && s.manual_assist_enabled) };
    saved.ai = { on: !!(s && s.ai && s.ai.ai_enabled.value), early: !!(s && s.ai && s.ai.ai_early_warning_enabled.value) };
    saved.profile = {}; PROFILE_FIELDS.forEach(f => saved.profile[f] = p && p[f] != null ? p[f] : '');
    saved.conn = { base: getApiBase(), token: getToken() };
    daily = saved.profile.daily_cap_s !== '' && saved.profile.daily_cap_s != null;
  }
  const isDirty = group => JSON.stringify(cur[group]) !== JSON.stringify(saved[group]);
  const dirtyField = (g, k) => JSON.stringify(cur[g][k]) !== JSON.stringify(saved[g][k]);
  const anyDirty = () => ['profile','control','ai','conn'].some(isDirty);

  // ---- controls ----
  function row(g, k, title, desc, control){ const r = h('div', { class: 'row-s' + (dirtyField(g, k) ? ' dirty' : ''), 'data-k': g + '.' + k }, h('div', { class: 'meta' }, h('div', { class: 't' }, title), h('div', { class: 'd' }, desc), h('div', { class: 'err', id: 'e-' + g + '-' + k, role: 'alert' }, errors[g + '.' + k] || '')), control); return r; }
  function toggle(g, k, { disabled } = {}){ const b = h('button', { class: 'switch', role: 'switch', 'aria-checked': String(!!cur[g][k]), disabled, 'aria-label': k, onclick: () => { cur[g][k] = !cur[g][k]; if (g === 'ai' && k === 'on' && !cur.ai.on) {/* early warning keeps its remembered value */} render(); } }); return b; }
  function numberField(g, k, unit, { min, max, step = 1, slider = false } = {}){
    const inp = h('input', { class: 'inp' + (errors[g + '.' + k] ? ' invalid' : ''), type: 'number', inputmode: 'decimal', min, max, step, value: cur[g][k], 'aria-label': k, 'aria-describedby': 'e-' + g + '-' + k, oninput: e => { cur[g][k] = e.target.value === '' ? '' : Number(e.target.value); delete errors[g + '.' + k]; if (rng) rng.value = cur[g][k]; touch(); } });
    let rng = slider ? h('input', { class: 'range', type: 'range', min, max, step, value: cur[g][k] === '' ? min : cur[g][k], 'aria-label': k + ' slider', oninput: e => { cur[g][k] = Number(e.target.value); inp.value = cur[g][k]; delete errors[g + '.' + k]; touch(); } }) : null;
    return h('div', { style: { display: 'flex', flexDirection: 'column', gap: '8px' } }, h('div', { class: 'unit' }, inp, h('span', {}, unit)), rng);
  }
  function textField(g, k, { max = 80, area = false, ph = '' } = {}){ const T = area ? 'textarea' : 'input'; return h(T, { class: 'inp' + (errors[g + '.' + k] ? ' invalid' : ''), maxlength: max, rows: area ? 3 : null, placeholder: ph, value: area ? null : cur[g][k], 'aria-label': k, oninput: e => { cur[g][k] = e.target.value; delete errors[g + '.' + k]; touch(); } }, area ? cur[g][k] : null); }
  const touch = () => { updateBar(); root.querySelectorAll('.row-s').forEach(r => { const [g, k] = r.dataset.k.split('.'); r.classList.toggle('dirty', dirtyField(g, k)); }); };

  function render(){
    if (!cur) { root.replaceChildren(h('div', { class: 'card' }, h('div', { class: 'skeleton', style: { height: '200px' } }))); return; }
    const s = state.settings, aiSet = s && s.ai, early = aiSet && aiSet.ai_early_warning_enabled;
    const card = (id, title, desc, ...rows) => { const c = h('section', { class: 'card setcard', id: 'cat-' + id, 'data-cat': id, tabindex: '-1', 'aria-labelledby': 'h-' + id }, h('h2', { id: 'h-' + id }, title), h('p', { class: 'desc' }, desc), ...rows); secs[id] = c; return c; };
    const modeSel = h('select', { class: 'sel', 'aria-label': 'Control mode', onchange: e => { cur.control.mode = e.target.value; touch(); } }, ['MANUAL','AUTO'].map(m => h('option', { value: m, selected: cur.control.mode === m }, m === 'AUTO' ? 'Auto — the backend runs the pump' : 'Manual — I decide')));
    const blockers = s && s.auto_blockers && s.auto_blockers.length ? s.auto_blockers : [];
    const dailyChk = h('input', { type: 'checkbox', checked: daily, id: 'dchk', onchange: e => { daily = e.target.checked; cur.profile.daily_cap_s = daily ? (cur.profile.daily_cap_s || cur.profile.max_runtime_s || '') : ''; render(); } });
    const sections = [
      card('control', 'Control', 'How the pump is operated. Changes are applied when you save.',
        row('control', 'mode', 'Control mode', 'Auto lets the backend start and stop the pump from the plant profile thresholds. Manual alerts you instead.', modeSel),
        cur.control.mode === 'AUTO' && blockers.length ? h('div', { class: 'note', style: { color: '#8a5d06' } }, 'Auto is not ready yet: ' + blockers.map(b => typeof b === 'string' ? b : (b.message || b.code || JSON.stringify(b))).join('; ')) : null,
        row('control', 'assist', 'Manual Assist', 'In Manual mode the backend steps in if you ignore a start/stop alert past the grace time.', toggle('control', 'assist'))),
      card('plant', 'Plant profile', 'Describe what you grow. The thresholds drive alerts and Auto mode. The backend refuses pump ON and Auto until a valid profile is saved — there is no default profile.',
        row('profile', 'name', 'Profile name', 'A short label, 1–80 characters.', textField('profile', 'name')),
        row('profile', 'plant_type', 'Plant type', 'For example tomato or wheat.', textField('profile', 'plant_type', { max: 500 })),
        row('profile', 'growth_stage', 'Growth stage', 'Optional.', textField('profile', 'growth_stage', { max: 500 })),
        row('profile', 'soil_type', 'Soil type', 'Optional.', textField('profile', 'soil_type', { max: 500 })),
        row('profile', 'growing_context', 'Growing context', 'Optional. Pot, greenhouse, open field…', textField('profile', 'growing_context', { max: 500 })),
        row('profile', 'moisture_start_pct', 'Start watering at', 'Moisture at or below this value means watering is required.', numberField('profile', 'moisture_start_pct', '%', { min: 1, max: 99, step: 0.5, slider: true })),
        row('profile', 'moisture_stop_pct', 'Stop watering at', 'Moisture at or above this value means stop. Must be higher than the start value.', numberField('profile', 'moisture_stop_pct', '%', { min: 1, max: 100, step: 0.5, slider: true })),
        row('profile', 'notes', 'Notes', 'Optional, up to 500 characters.', textField('profile', 'notes', { max: 500, area: true }))),
      card('pump', 'Pump safety & timing', 'Safety limits the backend enforces on every pump command.',
        row('profile', 'sensor_freshness_s', 'Sensor freshness limit', 'Readings older than this are not trusted for control. Minimum 5 s.', numberField('profile', 'sensor_freshness_s', 'seconds', { min: 5, max: MAXT })),
        row('profile', 'max_runtime_s', 'Maximum pump runtime', 'The pump is stopped after this long.', numberField('profile', 'max_runtime_s', 'seconds', { min: 1, max: MAXT })),
        row('profile', 'min_off_s', 'Minimum off time (cool-down)', 'Wait this long between runs.', numberField('profile', 'min_off_s', 'seconds', { min: 1, max: MAXT })),
        row('profile', 'manual_assist_start_grace_s', 'Assist grace — start', 'How long Manual Assist waits before starting the pump itself.', numberField('profile', 'manual_assist_start_grace_s', 'seconds', { min: 1, max: MAXT })),
        row('profile', 'manual_assist_stop_grace_s', 'Assist grace — stop', 'How long Manual Assist waits before stopping the pump itself.', numberField('profile', 'manual_assist_stop_grace_s', 'seconds', { min: 1, max: MAXT })),
        row('profile', 'daily_cap_s', 'Daily runtime cap', 'Optional. Total pump seconds per day; must be at least the maximum runtime.', h('div', { style: { display: 'flex', flexDirection: 'column', gap: '8px' } }, h('label', { style: { display: 'flex', gap: '8px', alignItems: 'center', fontSize: '14px' } }, dailyChk, 'Limit pump time per day'), daily ? numberField('profile', 'daily_cap_s', 'seconds', { min: 1, max: MAXT }) : null))),
      card('ai', 'AI', 'The AI predicts and recommends. Auto and Manual control are rule-based and do not depend on it.',
        row('ai', 'on', 'Use the AI', 'Master switch for predictions and recommendations.', toggle('ai', 'on')),
        row('ai', 'early', 'Early watering warnings', early && early.disabled_reason ? 'Unavailable: ' + early.disabled_reason : 'Warn before the start threshold is reached.', toggle('ai', 'early', { disabled: !cur.ai.on }))),
      card('conn', 'Connection', 'Where this app finds the AeroSoil backend. Stored in this browser only.',
        row('conn', 'base', 'API address', 'For example http://127.0.0.1:8000', textField('conn', 'base', { max: 200, ph: DEFAULTS.apiBase })),
        row('conn', 'token', 'API token', 'Needed only when the backend has API_AUTH_TOKEN set. Never shown in logs.', h('input', { class: 'inp', type: 'password', autocomplete: 'off', value: cur.conn.token, 'aria-label': 'API token', oninput: e => { cur.conn.token = e.target.value; touch(); } })),
        h('div', { style: { paddingTop: '4px' } }, h('button', { class: 'btn', id: 'btn-test', onclick: testConnection }, icon('refresh', 16), 'Test connection'), h('span', { id: 'test-res', class: 'note', style: { marginLeft: '12px' }, role: 'status' }))),
    ].filter(c => mode === 'page' || c.dataset.cat !== 'conn');
    root.replaceChildren(...sections); updateBar(); paintCats();
    Object.keys(errors).length && focusFirstError();
  }
  function updateBar(){ const d = anyDirty(); bar.classList.toggle('clean', !d && mode === 'page'); status.textContent = saving ? 'Saving…' : d ? 'Unsaved changes' : (mode === 'onboarding' ? 'Fill in the required fields, then continue.' : 'All changes saved'); bSave.disabled = saving || (mode === 'page' && !d); bReset.disabled = saving || !d; bSave.replaceChildren(saving ? h('span', { class: 'spinner' }) : '', saving ? ' Saving' : (mode === 'onboarding' ? 'Save and continue' : 'Save changes')); }
  function focusFirstError(){ const k = Object.keys(errors)[0]; const r = root.querySelector(`[data-k="${k}"] input, [data-k="${k}"] textarea, [data-k="${k}"] select`); r && r.focus({ preventScroll: false }); }

  // ---- validation: mirrors backend/services/settings_service.validate_profile ----
  function validate(){
    Object.keys(errors).forEach(k => delete errors[k]); const p = cur.profile, e = (k, m) => errors['profile.' + k] = m; const num = v => v !== '' && v != null && Number.isFinite(Number(v));
    if (!String(p.name || '').trim() || p.name.length > 80) e('name', 'Required, 1–80 characters.');
    ['plant_type','growth_stage','soil_type','growing_context','notes'].forEach(f => { if ((p[f] || '').length > 500) e(f, 'At most 500 characters.'); });
    if (!num(p.moisture_start_pct)) e('moisture_start_pct', 'Enter a number.'); else if (!(p.moisture_start_pct > 0 && p.moisture_start_pct < 100)) e('moisture_start_pct', 'Must be above 0 and below 100.');
    if (!num(p.moisture_stop_pct)) e('moisture_stop_pct', 'Enter a number.'); else if (!(p.moisture_stop_pct > 0 && p.moisture_stop_pct <= 100)) e('moisture_stop_pct', 'Must be above 0 and at most 100.');
    if (num(p.moisture_start_pct) && num(p.moisture_stop_pct) && !(p.moisture_start_pct < p.moisture_stop_pct)) e('moisture_stop_pct', 'Must be higher than the start value.');
    const T = { sensor_freshness_s: 5, max_runtime_s: 1, min_off_s: 1, manual_assist_start_grace_s: 1, manual_assist_stop_grace_s: 1 };
    for (const [f, min] of Object.entries(T)) { if (!num(p[f]) || !Number.isInteger(Number(p[f]))) e(f, 'Enter a whole number of seconds.'); else if (p[f] < min || p[f] > MAXT) e(f, `Between ${min} and ${MAXT} seconds.`); }
    if (daily) { if (!num(p.daily_cap_s) || !Number.isInteger(Number(p.daily_cap_s)) || p.daily_cap_s < 1 || p.daily_cap_s > MAXT) e('daily_cap_s', `Whole seconds between 1 and ${MAXT}.`); else if (num(p.max_runtime_s) && p.daily_cap_s < p.max_runtime_s) e('daily_cap_s', 'Must be at least the maximum runtime.'); }
    try { const u = new URL(cur.conn.base); if (!/^https?:$/.test(u.protocol)) throw 0; } catch { errors['conn.base'] = 'Enter a full address starting with http:// or https://'; }
    return !Object.keys(errors).length;
  }
  async function save(){
    if (saving) return; if (!validate()) { render(); toast('Please fix the highlighted fields.', 'bad'); return; }
    saving = true; updateBar(); let failed = false;
    try {
      if (isDirty('conn')) { localStorage.setItem(LS.api, cur.conn.base.replace(/\/+$/, '')); localStorage.setItem(LS.token, cur.conn.token); }
      if (isDirty('profile') || (mode === 'onboarding' && !(state.profile && state.profile.complete))) {
        const body = {}; PROFILE_FIELDS.forEach(f => { let v = cur.profile[f]; if (f === 'daily_cap_s' && !daily) return; if (v === '' || v == null) { if (['name'].includes(f) || NUM.has(f)) { /* required numbers validated above */ } else return; } body[f] = NUM.has(f) ? Number(v) : v; });
        const r = await api.saveProfile(body);
        if (!r.ok) { failed = true; (r.data && r.data.errors || []).forEach(x => errors['profile.' + x.field] = x.message); if (!(r.data && r.data.errors)) toast(r.error, 'bad'); }
      }
      if (!failed && cur.control.mode !== saved.control.mode) { const r = await api.setMode(cur.control.mode); if (!r.ok) { failed = true; errors['control.mode'] = r.status === 409 && r.data && r.data.blockers ? 'Auto cannot be enabled yet: ' + [].concat(r.data.blockers).map(b => typeof b === 'string' ? b : (b.message || b.code)).join('; ') : r.error; } }
      if (!failed) { const patch = {}; if (cur.control.assist !== saved.control.assist) patch.manual_assist_enabled = cur.control.assist; if (cur.ai.on !== saved.ai.on) patch.ai_enabled = cur.ai.on; if (cur.ai.early !== saved.ai.early) patch.ai_early_warning_enabled = cur.ai.early;
        if (Object.keys(patch).length) { const r = await api.patchSettings(patch); if (!r.ok) { failed = true; const field = r.data && r.data.setting; errors[field === 'ai_early_warning_enabled' ? 'ai.early' : 'control.assist'] = r.error; } } }
    } finally { saving = false; }
    await refresh('settings', 'profile', 'pump'); 
    if (failed) { fromServerKeepEdits(); render(); toast('Some settings could not be saved. Nothing is hidden: see the messages next to each field.', 'bad'); return; }
    fromServer(); cur = clone(saved); render(); toast('Settings saved.', 'ok'); onSaved && onSaved();
  }
  function fromServerKeepEdits(){ const keep = clone(cur); fromServer(); cur = keep; }
  async function restoreDefaults(){
    const ok = await confirmDialog({ title: 'Restore defaults?', body: 'This resets the connection settings in this browser to their defaults (local backend address, no token). Your saved plant profile and control settings on the backend are not changed — the backend has no default plant profile by design.', confirmLabel: 'Restore defaults', danger: true });
    if (!ok) return; localStorage.removeItem(LS.api); localStorage.removeItem(LS.token); cur.conn = { base: DEFAULTS.apiBase, token: '' }; saved.conn = { base: DEFAULTS.apiBase, token: '' }; render(); toast('Connection defaults restored.', 'ok'); refresh();
  }
  async function testConnection(){
    const b = root.querySelector('#btn-test'), out = root.querySelector('#test-res'); b.disabled = true; out.textContent = 'Testing…';
    const r = await api.health({ base: cur.conn.base, token: cur.conn.token, timeout: 5000 });
    b.disabled = false;
    if (r.network) out.textContent = '✕ ' + r.error; else if (r.status === 401) out.textContent = '✕ The backend answered but rejected the token.';
    else if (r.data && r.data.services) out.textContent = (r.ok ? '✓ Connected' : '⚠ Connected, backend reports ' + (r.data.status || 'a problem')) + ' — database ' + r.data.services.database.status + ', MQTT ' + r.data.services.mqtt_broker.status + ', device ' + r.data.services.devices.status + '.'; else out.textContent = '✕ ' + (r.error || 'Unexpected answer.');
  }
  // ---- category bar: scroll to the category; shake up-down when you are already on it ----
  function paintCats(){
    const list = cats.filter(c => mode === 'page' || c.id !== 'conn');
    catbar.replaceChildren(...list.map(c => h('button', { role: 'tab', 'aria-current': String(activeCat === c.id), 'aria-selected': String(activeCat === c.id), 'data-c': c.id, onclick: () => goCat(c.id) }, c.label)));
  }
  function goCat(id){ const sec = secs[id]; if (!sec) return; if (id === activeCat && inView(sec)) { sec.classList.remove('shake'); void sec.offsetWidth; sec.classList.add('shake'); return; } activeCat = id; paintCats(); sec.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' }); }
  const inView = sec => { const r = sec.getBoundingClientRect(); return Math.abs(r.top - 150) < 90; };
  let ticking = false; const onScroll = () => { if (ticking) return; ticking = true; requestAnimationFrame(() => { ticking = false; let best = activeCat, bd = 1e9; Object.entries(secs).forEach(([id, s]) => { if (!s.isConnected) return; const d = Math.abs(s.getBoundingClientRect().top - 150); if (d < bd) { bd = d; best = id; } }); if (best !== activeCat) { activeCat = best; paintCats(); } }); };
  window.addEventListener('scroll', onScroll, { passive: true });
  async function load(){ await refresh('settings', 'profile'); fromServer(); cur = clone(saved); loaded = true; render(); }
  load();
  return { catbar, root, bar, isDirty: anyDirty, destroy(){ window.removeEventListener('scroll', onScroll); }, reload: load };
}
