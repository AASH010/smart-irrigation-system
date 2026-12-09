import { h, icon, attachTip, toast, confirmDialog } from './ui.js';
import { state, subscribe, healthDots, mode, cap, refresh } from './store.js';
import { api } from './api.js';
import { LS } from './config.js';
import { navigate } from './router.js';

export const NAV = [
  { id:'structure', label:'Structure', icon:'structure', key:'S' }, { id:'health', label:'Health', icon:'health', key:'H' },
  { id:'log', label:'Log', icon:'log', key:'L' }, { id:'settings', label:'Settings', icon:'settings', key:',' }, { id:'about', label:'About', icon:'about', key:'A' },
];
const TITLES = { dashboard:'Dashboard', structure:'Structure', health:'Health', log:'Log', settings:'Settings', about:'About' };

export function buildShell(route){
  const collapsed = localStorage.getItem(LS.sidebar) === '1';
  const root = h('div', { class: 'app app-light' + (collapsed ? ' collapsed' : '') });
  const toggle = h('button', { class: 'icon-btn', 'aria-label': 'Collapse or expand sidebar', 'aria-expanded': String(!collapsed), onclick: () => {
    const c = root.classList.toggle('collapsed'); localStorage.setItem(LS.sidebar, c ? '1' : '0'); toggle.setAttribute('aria-expanded', String(!c)); } }, icon('panel'));
  const homeLink = h('a', { href: '#/dashboard', 'aria-label': 'AeroSoil dashboard', style: { display: 'contents' } }, h('img', { class: 'logo', src: 'assets/AeroSoil_Logo_transparent.png', alt: 'AeroSoil' }));
  const nav = h('nav', { class: 'nav', 'aria-label': 'Main' },
    h('a', { href: '#/dashboard', 'aria-current': route === 'dashboard' ? 'page' : null, 'data-label': 'Dashboard' }, icon('dash'), h('span', { class: 'lbl' }, 'Dashboard')),
    NAV.map(n => h('a', { href: '#/' + n.id, 'aria-current': route === n.id ? 'page' : null, 'data-label': n.label }, icon(n.icon), h('span', { class: 'lbl' }, n.label))));
  nav.querySelectorAll('a').forEach(a => attachTip(a, () => root.classList.contains('collapsed') ? a.dataset.label : ''));
  nav.addEventListener('click', () => root.classList.remove('drawer-open'));
  const side = h('aside', { class: 'side' }, h('div', { class: 'side-head' }, homeLink, toggle), nav, h('div', { class: 'side-foot' }, 'AeroSoil'));
  const menuBtn = h('button', { class: 'icon-btn menu-btn', 'aria-label': 'Open navigation', onclick: () => root.classList.toggle('drawer-open') }, icon('menu'));
  const dotsEl = h('div', { class: 'dots', role: 'group', 'aria-label': 'System health' });
  const modeEl = h('div', { style: { display: 'flex', alignItems: 'center', gap: '8px' } });
  const top = h('header', { class: 'topbar' }, menuBtn, h('div', { class: 'title' }, TITLES[route] || ''), modeEl, dotsEl);
  const content = h('main', { class: 'content', id: 'content' });
  const toasts = h('div', { class: 'toasts', 'aria-live': 'polite' });
  const scrim = h('div', { class: 'scrim', onclick: () => root.classList.remove('drawer-open') });
  root.append(side, h('div', { class: 'main' }, top, content), toasts);
  new MutationObserver(() => { if (root.classList.contains('drawer-open')) root.append(scrim); else scrim.remove(); }).observe(root, { attributes: true, attributeFilter: ['class'] });

  function paint(){
    dotsEl.replaceChildren(...healthDots().map(d => h('button', { class: 'hdot', title: d.label + (d.detail ? ' — ' + d.detail : ''), 'aria-label': d.key + ': ' + d.label, onclick: () => navigate('/health?tab=' + d.key) },
      h('span', { class: 'dot ' + (d.tone === 'unk' ? '' : d.tone) }), h('span', { class: 'n' }, d.key === 'ai' ? 'AI' : d.key === 'mqtt' ? 'MQTT' : cap(d.key)))));
    paintMode(modeEl);
    paintAlerts(toasts);
  }
  const unsub = subscribe(paint); paint();
  return { root, content, destroy: unsub };
}

function paintMode(el){
  const s = state.settings; if (!s) { el.replaceChildren(h('span', { class: 'chip mute' }, state.reachable === false ? 'Mode unknown' : 'Mode …')); return; }
  const seg = h('div', { class: 'seg', role: 'group', 'aria-label': 'Control mode' },
    ['AUTO', 'MANUAL'].map(m => h('button', { 'aria-pressed': String(s.mode === m), onclick: () => switchMode(m, s.mode) }, m === 'AUTO' ? 'Auto' : 'Manual')));
  const kids = [h('div', { class: 'mode-pill' }, h('span', {}, 'Mode'), seg)];
  if (s.manual_assist_enabled) kids.push(h('span', { class: 'assist-ico', title: 'Manual Assist is on', role: 'img', 'aria-label': 'Manual Assist on' }, icon('assist', 18)));
  el.replaceChildren(...kids);
}
export async function switchMode(next, cur){
  if (next === cur) return;
  const ok = await confirmDialog({ title: 'Switch to ' + (next === 'AUTO' ? 'Auto' : 'Manual') + ' mode?', body: next === 'AUTO' ? 'In Auto mode the backend starts and stops the pump by itself using the plant profile thresholds. The backend refuses this until a valid plant profile exists.' : 'In Manual mode you decide when the pump runs. The backend will alert you at the thresholds.', confirmLabel: 'Switch mode' });
  if (!ok) return;
  const r = await api.setMode(next);
  if (r.ok) { toast('Mode is now ' + next, 'ok'); }
  else if (r.status === 409 && r.data && r.data.blockers) toast('Auto cannot start yet: ' + [].concat(r.data.blockers).map(b => typeof b === 'string' ? b : (b.message || b.code || JSON.stringify(b))).join('; '), 'bad');
  else toast(r.error, 'bad');
  refresh('settings', 'pump');
}

// ---- backend pump notifications (alerts of category action_required) ----
const shown = new Set();
function paintAlerts(host){
  const acts = state.alerts.filter(a => a.category === 'action_required' && (a.status === 'active' || a.status === 'acknowledged'));
  const ids = new Set(acts.map(a => a.alert_id));
  host.querySelectorAll('.pop[data-aid]').forEach(p => { if (!ids.has(p.dataset.aid)) { p.classList.add('out'); setTimeout(() => p.remove(), 220); shown.delete(p.dataset.aid); } });
  for (const a of acts) {
    if (shown.has(a.alert_id)) continue; shown.add(a.alert_id);
    const on = a.recommended_action === 'pump_on';
    const detail = [a.moisture_pct != null ? 'Moisture ' + Number(a.moisture_pct).toFixed(1) + ' %' : null, a.threshold_pct != null ? 'threshold ' + a.threshold_pct + ' %' : null, a.deadline_ts ? 'respond by ' + new Date(a.deadline_ts * 1000).toLocaleTimeString() : null].filter(Boolean).join(' · ');
    const pop = h('div', { class: 'pop' + (a.severity === 'critical' || a.severity === 'error' ? ' bad' : ''), 'data-aid': a.alert_id, role: 'alertdialog', 'aria-label': 'Pump notification' });
    const busy = b => pop.querySelectorAll('button').forEach(x => x.disabled = b);
    pop.append(h('h3', {}, icon('drop', 18), on ? 'Pump should be turned ON' : 'Pump should be turned OFF'), h('p', {}, a.message || (on ? 'Soil moisture is at the start threshold.' : 'Soil moisture reached the stop threshold.')), detail ? h('p', { class: 'note' }, detail) : null,
      h('div', { class: 'row' },
        h('button', { class: 'btn primary sm', onclick: async () => { busy(true); const r = await api.alertAction(a.alert_id, a.recommended_action); if (r.ok) toast(on ? 'Pump ON requested — waiting for the device to confirm.' : 'Pump OFF requested — waiting for the device to confirm.', 'info'); else toast(r.error, 'bad'); busy(false); refresh('alerts', 'pump'); } }, on ? 'Turn pump on' : 'Turn pump off'),
        a.status === 'active' ? h('button', { class: 'btn sm', onclick: async () => { busy(true); const r = await api.ackAlert(a.alert_id); if (!r.ok) toast(r.error, 'bad'); busy(false); refresh('alerts'); } }, 'I\'m handling it') : h('span', { class: 'chip info' }, 'Acknowledged'),
        h('button', { class: 'btn ghost sm', onclick: () => { pop.classList.add('out'); setTimeout(() => pop.remove(), 220); } }, 'Dismiss')));
    host.append(pop);
  }
}
