// Shared live state: one poller per resource, subscribers re-render on change. Honest about staleness and unreachable backend.
import { api } from './api.js';
import { DEFAULTS } from './config.js';
export const state = { health:null, healthErr:null, latest:null, latestErr:null, history:[], pump:null, pumpErr:null, settings:null, settingsErr:null, alerts:[], alertsErr:null, aiForecast:null, aiStatus:null, aiErr:null, profile:undefined, lastOk:{}, reachable:null };
const subs = new Set(); const timers = []; let running = false;
export function subscribe(fn){ subs.add(fn); return () => subs.delete(fn); }
function emit(){ subs.forEach(f => { try { f(state); } catch (e) { console.error(e); } }); }
function mark(k, r){ if (r.ok) state.lastOk[k] = Date.now(); if (!r.network) state.reachable = true; else state.reachable = false; }
const jobs = {
  health: async () => { const r = await api.health(); mark('health', r); if (r.data && r.data.services) { state.health = r.data; state.healthErr = null; } else { state.healthErr = r.error || 'No health data.'; if (r.network) state.health = null; } },
  latest: async () => { const r = await api.latest(); mark('latest', r); if (r.ok) { state.latest = r.data && r.data.data; state.latestErr = null; } else state.latestErr = r.error; },
  history: async () => { const r = await api.history(100); mark('history', r); if (r.ok && r.data) state.history = (r.data.data || []).slice().sort((a,b) => a.timestamp - b.timestamp); },
  pump: async () => { const r = await api.pumpStatus(); mark('pump', r); if (r.ok) { state.pump = r.data; state.pumpErr = null; } else state.pumpErr = r.error; },
  settings: async () => { const r = await api.settings(); mark('settings', r); if (r.ok) { state.settings = r.data; state.settingsErr = null; } else state.settingsErr = r.error; },
  alerts: async () => { const r = await api.alerts('open'); mark('alerts', r); if (r.ok) { state.alerts = (r.data && r.data.alerts) || []; state.alertsErr = null; } else state.alertsErr = r.error; },
  ai: async () => { const [f, s] = await Promise.all([api.aiForecast(), api.aiStatus()]); mark('ai', f); if (f.ok) { state.aiForecast = f.data; state.aiErr = null; } else state.aiErr = f.error; if (s.ok) state.aiStatus = s.data; },
  profile: async () => { const r = await api.profile(); if (r.ok) state.profile = r.data; },
};
export async function refresh(...names){ await Promise.all((names.length ? names : Object.keys(jobs)).map(n => jobs[n]())); emit(); }
export function start(){
  if (running) return; running = true;
  const P = DEFAULTS.pollMs;
  const every = (names, ms) => { const f = () => refresh(...names); f(); timers.push(setInterval(() => { if (!document.hidden) f(); }, ms)); };
  every(['latest','pump','alerts'], P.fast); every(['health','settings'], P.mid); every(['history','ai','profile'], P.slow);
}
export function stop(){ timers.forEach(clearInterval); timers.length = 0; running = false; }
// ---- derived helpers ----
export function ageSeconds(ts){ return ts == null ? null : Math.max(0, Date.now()/1000 - ts); }
export function telemetryStatus(){
  if (state.reachable === false) return { key:'off', label:'Backend unreachable' };
  const l = state.latest; if (!l) return { key:'none', label:'No readings yet' };
  const a = ageSeconds(l.timestamp); const lim = (state.pump && state.pump.telemetry_freshness && state.pump.telemetry_freshness.max_age_s) || 60;
  if (a > Math.max(lim, 60)) return { key:'stale', label:'Stale · ' + fmtAge(a) };
  return { key:'live', label:'Live' };
}
export function fmtAge(s){ if (s == null) return '—'; if (s < 90) return Math.round(s) + ' s ago'; if (s < 5400) return Math.round(s/60) + ' min ago'; return Math.round(s/3600) + ' h ago'; }
const TONE = { up:'ok', healthy:'ok', degraded:'warn', down:'bad', unhealthy:'bad', unknown:'unk' };
export function healthDots(){
  if (state.reachable === false || !state.health) return ['ai','hardware','mqtt','database'].map(k => ({ key:k, tone:'unk', label: state.reachable === false ? 'Backend unreachable' : 'Not verified', detail: state.healthErr || '' }));
  const s = state.health.services || {}, c = state.health.components || {};
  const mk = (key, o, extra) => ({ key, tone: o ? (TONE[o.status] || 'unk') : 'unk', label: o ? cap(o.status) : 'Not verified', detail: (o && (o.error || (o.detail && o.detail.note))) || extra || '' });
  return [ mk('ai', c.ai), mk('hardware', s.devices), mk('mqtt', s.mqtt_broker), mk('database', s.database) ];
}
export function cap(s){ return String(s || '').replace(/_/g,' ').replace(/^./, c => c.toUpperCase()); }
export function mode(){
  const s = state.settings, p = state.pump; if (!s) return null;
  if (p && p.emergency_stop_active) return 'emergency';
  if (s.mode === 'AUTO') return 'auto'; return s.manual_assist_enabled ? 'assist' : 'manual';
}
