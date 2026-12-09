import { h, toast, infoDialog, icon } from '../ui.js';
import { buildShell } from '../shell.js';
import { api, request } from '../api.js';
import { cap } from '../store.js';

const LEVELS = ['debug', 'info', 'warning', 'error', 'critical'];
const CATS = ['ingest', 'pump', 'alert', 'ai', 'mode', 'settings', 'system'];
export async function mount(){
  const shell = buildShell('log');
  const f = { min: 'info', exact: '', category: '', q: '', start: '', end: '', limit: 50, auto: false }; let rows = [], cursor = null, loading = false, err = null, tab = 'events', audit = true, timer = null, lineage = null;
  const body = h('div'); const info = h('span', { class: 'note', role: 'status' });
  const sel = (label, key, opts, w) => h('div', { class: 'fld' }, h('label', {}, label), h('select', { class: 'sel', style: w ? { width: w } : null, onchange: e => { f[key] = e.target.value; reload(); } }, opts.map(([v, t]) => h('option', { value: v, selected: String(f[key]) === String(v) }, t))));
  const tabsEl = h('div', { class: 'tabs', role: 'tablist' }, [['events', 'System events'], ['lineage', 'Message lineage']].map(([id, t]) => h('button', { role: 'tab', 'aria-selected': String(tab === id), onclick: () => { tab = id; paintTabs(); reload(); } }, t)));
  const paintTabs = () => { tabsEl.querySelectorAll('button').forEach((b, i) => b.setAttribute('aria-selected', String(['events', 'lineage'][i] === tab))); toolbar.hidden = tab !== 'events'; };
  const search = h('input', { class: 'inp', type: 'search', placeholder: 'Search loaded rows…', 'aria-label': 'Search loaded log rows', style: { minWidth: '200px' }, oninput: e => { f.q = e.target.value.toLowerCase(); paint(); } });
  const start = h('input', { class: 'inp', type: 'datetime-local', 'aria-label': 'From', onchange: e => { f.start = e.target.value; reload(); } }), end = h('input', { class: 'inp', type: 'datetime-local', 'aria-label': 'To', onchange: e => { f.end = e.target.value; reload(); } });
  const auto = h('button', { class: 'btn sm', 'aria-pressed': 'false', onclick: () => { f.auto = !f.auto; auto.setAttribute('aria-pressed', String(f.auto)); auto.classList.toggle('lime', f.auto); clearInterval(timer); if (f.auto) timer = setInterval(() => { if (!document.hidden) reload(true); }, 5000); } }, icon('refresh', 15), 'Auto-refresh');
  const toolbar = h('div', { class: 'toolbar' },
    sel('Level (and above)', 'min', [['', 'All levels'], ...LEVELS.map(l => [l, cap(l) + ' and above'])]), sel('Exactly', 'exact', [['', 'Any'], ...LEVELS.map(l => [l, cap(l)])], '110px'), sel('Category', 'category', [['', 'All'], ...CATS.map(c => [c, cap(c)])], '120px'), sel('Rows per load', 'limit', [[25, '25'], [50, '50'], [100, '100'], [200, '200']], '90px'),
    h('div', { class: 'fld' }, h('label', {}, 'From'), start), h('div', { class: 'fld' }, h('label', {}, 'To'), end), h('div', { class: 'fld' }, h('label', {}, 'Search'), search),
    h('div', { class: 'fld' }, h('label', { class: 'sr-only' }, 'Actions'), h('div', { style: { display: 'flex', gap: '8px', paddingTop: '20px' } }, auto, h('button', { class: 'btn sm', onclick: () => { reload(); window.scrollTo({ top: 0, behavior: 'smooth' }); } }, 'Jump to latest'), h('button', { class: 'btn sm', onclick: exportCsv }, 'Export CSV'))));
  function query(){ const q = { limit: f.limit }; if (f.exact) q.severity = f.exact; else if (f.min) q.min_severity = f.min; if (f.category) q.category = f.category; if (f.start) q.start_time = f.start; if (f.end) q.end_time = f.end; return q; }
  async function reload(quiet){ cursor = null; await load(false, quiet); }
  async function load(more, quiet){
    if (loading) return; loading = true; if (!quiet) { err = null; paint(); }
    const r = tab === 'events' ? await api.logs({ ...query(), cursor: more ? cursor : undefined }) : await request('GET', '/api/logs/lineage', { query: { limit: f.limit, cursor: more ? lineage && lineage.next_cursor : undefined } });
    loading = false;
    if (!r.ok) { err = r.error; if (!more) rows = []; } else if (tab === 'events') { err = null; rows = more ? rows.concat(r.data.events) : r.data.events; cursor = r.data.next_cursor; audit = r.data.audit_ok !== false; } else { err = null; lineage = r.data; rows = more ? rows.concat(r.data.items) : r.data.items; lineage.next_cursor = r.data.next_cursor; cursor = r.data.next_cursor; }
    paint();
  }
  const text = r => tab === 'events' ? [r.event_type, r.category, r.source_component, r.reason, r.severity, r.status, r.device_id].join(' ').toLowerCase() : [r.state, r.reason, r.topic, r.device_id].join(' ').toLowerCase();
  function visible(){ return f.q ? rows.filter(r => text(r).includes(f.q)) : rows; }
  function paint(){
    const list = visible(); info.textContent = loading ? 'Loading…' : err ? '' : `${list.length} shown${f.q ? ' (filtered from ' + rows.length + ' loaded)' : ''}` + (cursor ? ' · more available' : '');
    if (err) { body.replaceChildren(h('div', { class: 'tbl-wrap' }, h('div', { class: 'errbox', role: 'alert' }, h('div', { class: 'big' }, 'Could not load the log'), h('div', {}, err), h('button', { class: 'btn sm', style: { marginTop: '12px' }, onclick: () => reload() }, 'Try again')))); return; }
    if (loading && !rows.length) { body.replaceChildren(h('div', { class: 'tbl-wrap', style: { padding: '16px' } }, [1, 2, 3, 4, 5].map(() => h('div', { class: 'skeleton', style: { height: '22px', margin: '12px 0' } })))); return; }
    if (!list.length) { body.replaceChildren(h('div', { class: 'tbl-wrap' }, h('div', { class: 'empty' }, h('div', { class: 'big' }, 'No log entries'), h('div', {}, rows.length ? 'Nothing matches your search.' : 'Nothing was recorded for these filters.')))); return; }
    const head = tab === 'events' ? ['Time', 'Level', 'Category', 'Event', 'Source', 'Message'] : ['Received', 'State', 'Topic', 'Device', 'In dataset', 'Reason'];
    const tr = r => tab === 'events' ? h('tr', { class: 'clk', tabindex: '0', onclick: () => detail(r), onkeydown: e => e.key === 'Enter' && detail(r) }, h('td', { class: 'mono', style: { whiteSpace: 'nowrap' } }, new Date(r.occurred_at).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' })), h('td', {}, h('span', { class: 'lvl ' + r.severity }, r.severity)), h('td', {}, cap(r.category)), h('td', { class: 'mono' }, r.event_type), h('td', {}, r.source_component), h('td', {}, r.reason || '—'))
      : h('tr', {}, h('td', { class: 'mono', style: { whiteSpace: 'nowrap' } }, new Date(r.received_at).toLocaleString()), h('td', {}, h('span', { class: 'chip ' + (r.in_main_dataset ? 'ok' : r.is_final ? 'warn' : 'info') }, cap(r.state))), h('td', { class: 'mono' }, r.topic || '—'), h('td', {}, r.device_id || '—'), h('td', {}, r.in_main_dataset ? 'Yes' : 'No'), h('td', {}, r.reason || '—'));
    body.replaceChildren(h('div', { class: 'tbl-wrap', style: { maxHeight: '68vh' } }, h('table', { class: 'tbl' }, h('thead', {}, h('tr', {}, head.map(x => h('th', {}, x)))), h('tbody', {}, list.map(tr)))),
      h('div', { style: { display: 'flex', alignItems: 'center', gap: '12px', padding: '12px 2px' } }, cursor ? h('button', { class: 'btn sm', disabled: loading, onclick: () => load(true) }, loading ? 'Loading…' : 'Load older entries') : h('span', { class: 'note' }, 'End of the log.')), !audit && tab === 'events' ? h('div', { class: 'note' }, '⚠ The backend reports its audit trail is not fully healthy.') : null);
  }
  function detail(r){
    const kv = [['Event', r.event_type], ['Level', r.severity], ['Category', r.category], ['Time', new Date(r.occurred_at).toLocaleString()], ['Source', r.source_component], ['Status', r.status], ['Device', r.device_id], ['User', r.user_id], ['Message', r.reason], ['Command', r.command_id], ['Alert', r.alert_id], ['Recommendation', r.recommendation_id], ['Correlation', r.correlation_id]].filter(x => x[1]);
    const d = r.details && typeof r.details === 'object' ? Object.entries(r.details).map(([k, v]) => [cap(k), typeof v === 'object' && v !== null ? Object.entries(v).map(([a, b]) => a + ': ' + b).join(', ') : String(v)]) : [];
    infoDialog('Log entry', h('dl', { class: 'kvlist' }, kv.map(([k, v]) => [h('dt', {}, k), h('dd', {}, String(v))]), d.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])));
  }
  function exportCsv(){ const list = visible(); if (!list.length) { toast('Nothing to export.', 'warn'); return; } const cols = ['occurred_at', 'severity', 'category', 'event_type', 'source_component', 'status', 'device_id', 'reason']; const q = v => '"' + String(v ?? '').replace(/"/g, '""') + '"'; const csv = [cols.join(',')].concat(list.map(r => cols.map(c => q(r[c])).join(','))).join('\n'); const a = h('a', { href: URL.createObjectURL(new Blob([csv], { type: 'text/csv' })), download: 'aerosoil-log.csv' }); document.body.append(a); a.click(); a.remove(); }
  shell.content.append(h('div', { class: 'page-head' }, h('h1', {}, 'Log'), h('p', {}, 'The unified system event log, newest first.')), tabsEl, toolbar, h('div', { style: { margin: '-4px 0 10px' } }, info), body);
  reload();
  return { el: shell.root, name: 'log', destroy(){ clearInterval(timer); shell.destroy(); } };
}
