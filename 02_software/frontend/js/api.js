// Thin client over the REAL backend routes (02_software/backend/api). No invented endpoints.
import { getApiBase, getToken } from './config.js';
export async function request(method, path, { body, query, timeout = 8000, base, token } = {}){
  const apiBase = (base || getApiBase()).replace(/\/+$/, '');
  let url; try { url = new URL(apiBase + path); } catch { return { ok: false, status: 0, data: null, error: 'The API address is not a valid URL.', network: true }; }
  if (query) for (const [k,v] of Object.entries(query)) if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, v);
  const headers = { Accept: 'application/json' };
  const t = token !== undefined ? token : getToken(); if (t) headers.Authorization = 'Bearer ' + t;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const ctl = new AbortController(); const timer = setTimeout(() => ctl.abort(), timeout);
  try {
    const res = await fetch(url, { method, headers, body: body !== undefined ? JSON.stringify(body) : undefined, signal: ctl.signal });
    let data = null; try { data = await res.json(); } catch { /* empty or non-JSON body */ }
    return { ok: res.ok, status: res.status, data, error: res.ok ? null : describe(res.status, data) };
  } catch (e) {
    return { ok: false, status: 0, data: null, error: e.name === 'AbortError' ? 'The backend did not answer in time.' : 'Cannot reach the backend at ' + apiBase + '.', network: true };
  } finally { clearTimeout(timer); }
}
function describe(status, data){
  if (status === 401) return 'The backend rejected the API token (401). Set it in Settings → Connection.';
  const d = data && (data.message || data.detail);
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map(x => x.msg || JSON.stringify(x)).join('; ');
  if (data && data.errors) return data.errors.map(e => e.field + ': ' + e.message).join('; ');
  return 'Request failed (' + status + ').';
}
export const api = {
  health: (o) => request('GET', '/api/health/', o),
  latest: () => request('GET', '/api/telemetry/latest'),
  history: (limit = 100, extra = {}) => request('GET', '/api/telemetry/history', { query: { limit, ...extra } }),
  pumpStatus: () => request('GET', '/api/pump/status'),
  pumpCommand: (desired_state, reason, idempotency_key) => request('POST', '/api/pump/commands', { body: { desired_state, source: 'USER', ...(reason ? { reason } : {}), ...(idempotency_key ? { idempotency_key } : {}) } }),
  pumpCommandGet: id => request('GET', '/api/pump/commands/' + encodeURIComponent(id)),
  emergencyStop: reason => request('POST', '/api/pump/emergency-stop', { body: reason ? { reason } : {} }),
  emergencyClear: () => request('POST', '/api/pump/emergency-stop/clear'),
  settings: () => request('GET', '/api/settings'),
  setMode: (mode, reason) => request('PATCH', '/api/settings/mode', { body: { mode, ...(reason ? { reason } : {}) } }),
  patchSettings: body => request('PATCH', '/api/settings', { body }),
  profile: () => request('GET', '/api/plant/profile'),
  saveProfile: p => request('PUT', '/api/plant/profile', { body: p }),
  alerts: (status = 'open', category) => request('GET', '/api/alerts', { query: { status, category } }),
  ackAlert: id => request('POST', '/api/alerts/' + encodeURIComponent(id) + '/acknowledge'),
  alertAction: (id, action) => request('POST', '/api/alerts/' + encodeURIComponent(id) + '/action', { body: { action } }),
  aiStatus: () => request('GET', '/api/ai/status'),
  aiForecast: () => request('GET', '/api/ai/forecast'),
  aiRecs: (limit = 10) => request('GET', '/api/ai/recommendations', { query: { limit } }),
  aiRespond: (id, response) => request('POST', '/api/ai/recommendations/' + encodeURIComponent(id) + '/respond', { body: { response } }),
  logs: query => request('GET', '/api/logs', { query }),
};
