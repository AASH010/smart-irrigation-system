// AI Assistant card: six sections, every value read from /api/ai/forecast and /api/ai/status (shapes: backend/services/ai_service.py,
// decision_engine.ai_view, 03_ai/src/irrigation_ai/recommendation.py). Nothing is estimated in the browser.
import { h, fmt } from './ui.js';
import { state, cap, fmtAge } from './store.js';

const HORIZONS = ['15', '30', '60'];                      // irrigation_ai.HORIZONS_MIN
const MODELS = [ { key: 'time_to_start', label: 'Time-to-start model', note: 'also produces the watering-need probabilities' }, { key: 'moisture_forecast_no_irrigation', label: 'Moisture forecast model', note: 'assumes the pump stays off' } ];
const REASONS = { watering_in_progress: 'The pump is running, so a time-to-start estimate does not apply.', start_threshold_reached: 'Moisture is already at or below the start threshold.', threshold_already_reached: 'Moisture is already at or below the start threshold.', pump_running: 'The pump is running.',
  ai_disabled: 'The AI is turned off in Settings.', sensor_data_unusable: 'The latest sensor data is stale or invalid.', insufficient_history: 'Not enough recent readings yet.', ai_unavailable: 'The AI models are not available.', prediction_unreliable: 'The prediction is too uncertain to rely on.' };
const label = t => cap(String(t || '').toLowerCase());
const reason = c => REASONS[c] || (c ? cap(c) : '');
const sec = (n, title, ...kids) => h('section', { class: 'ai-sec', 'aria-labelledby': 'ais-' + n }, h('h3', { id: 'ais-' + n }, h('i', {}, String(n)), title), ...kids);
const chip = (cls, t) => h('span', { class: 'chip ' + cls }, t);
const empty = t => h('div', { class: 'ai-empty' }, t);

export function renderAiCard(){
  const f = state.aiForecast, st = state.aiStatus, view = f && f.forecast, rec = view && view.recommendation, off = f && f.ai_enabled === false;
  const cur = state.latest && state.latest.sensors ? state.latest.sensors.soil_moisture_pct : null;
  const prof = state.profile && state.profile.profile; const policy = (st && st.policy) || {};
  const loaded = !!(st && st.available), versions = (st && st.model_versions) || {}, hashes = (st && st.model_hashes) || {};
  const pumpOn = !!(state.pump && state.pump.reported_state === true);
  const head = h('div', { class: 'ai-head' }, h('h2', { id: 'ai-h' }, 'AI assistant'), view ? h('span', { class: 'note' }, 'Assessment ' + (view.updated_at ? fmtAge((Date.now() - Date.parse(view.updated_at)) / 1000) : '')) : null);
  if (!f && state.aiErr) return [head, h('div', { class: 'ai-empty', role: 'alert' }, 'AI status unavailable: ' + state.aiErr)];

  // 1 ── model loading status
  const s1 = sec(1, 'Model loading status', !st ? empty(state.reachable === false ? 'Backend unreachable — model status not verified.' : 'Checking…') :
    h('div', { class: 'ai-rows' }, MODELS.map(m => { const v = versions[m.key], ok = loaded && v; return h('div', { class: 'ai-row' }, h('div', {}, h('div', { class: 'ai-t' }, m.label), h('div', { class: 'note' }, m.note + (ok && hashes[m.key] ? ' · sha ' + String(hashes[m.key]).slice(0, 8) : ''))), h('div', { class: 'ai-r' }, chip(ok ? 'lime' : 'bad', ok ? 'Loaded' : 'Not loaded'), h('span', { class: 'mono' }, ok ? 'v' + v : '—')));  }),
      !loaded && (st.degraded_reason || st.last_error) ? h('div', { class: 'note warn' }, 'Reason: ' + (st.degraded_reason || st.last_error)) : null));

  // 2 ── time to start
  const tts = rec && rec.time_to_start; let s2;
  if (off) s2 = empty('The AI is turned off.'); else if (!rec) s2 = empty('No assessment yet.');
  else if (!tts) s2 = h('div', {}, h('div', { class: 'ai-big mute' }, 'Not applicable'), h('div', { class: 'note' }, reason(rec.reason_code) || 'No estimate for the current state.'));
  else { const max = Math.max(60, tts.p90_min * 1.1), pc = v => Math.min(100, v / max * 100) + '%';
    s2 = h('div', {}, h('div', { class: 'ai-big' }, '≈ ' + Math.round(tts.p50_min), h('small', {}, ' min')), h('div', { class: 'note' }, 'until moisture reaches the start threshold' + (prof ? ' (' + prof.moisture_start_pct + ' %)' : '')),
      h('div', { class: 'rangebar', role: 'img', 'aria-label': `Likely between ${Math.round(tts.p10_min)} and ${Math.round(tts.p90_min)} minutes, median ${Math.round(tts.p50_min)}` }, h('i', { style: { left: pc(tts.p10_min), width: `calc(${pc(tts.p90_min)} - ${pc(tts.p10_min)})` } }), h('b', { style: { left: pc(tts.p50_min) } })),
      h('dl', { class: 'kvlist' }, h('dt', {}, 'Optimistic (P10)'), h('dd', {}, Math.round(tts.p10_min) + ' min'), h('dt', {}, 'Median (P50)'), h('dd', {}, Math.round(tts.p50_min) + ' min'), h('dt', {}, 'Cautious (P90)'), h('dd', {}, (tts.upper_is_capped ? '≥ ' : '') + Math.round(tts.p90_min) + ' min')),
      tts.upper_is_capped ? h('div', { class: 'note' }, 'P90 reached the model’s upper limit: read it as “at least this long”.') : null); }
  const s2full = sec(2, 'Time to start', s2);

  // 3 ── watering-need probability
  const probs = rec && rec.watering_need_probability && Object.keys(rec.watering_need_probability).length ? rec.watering_need_probability : null;
  const s3 = sec(3, 'Watering need probability', off ? empty('The AI is turned off.') : !rec ? empty('No assessment yet.') : !probs ? empty(reason(rec.reason_code) || 'No probabilities for the current state.') :
    h('div', {}, h('div', { class: 'note', style: { marginBottom: '8px' } }, 'Chance that moisture reaches the start threshold within…'), HORIZONS.map(k => { const p = probs[k]; if (p == null) return null; const warn = String(policy.soon_horizon_min) === k && policy.soon_probability != null;
      return h('div', { class: 'prob' }, h('span', { class: 'ph' }, k + ' min'), h('div', { class: 'pbar', role: 'img', 'aria-label': k + ' minutes: ' + Math.round(p * 100) + ' percent' }, h('i', { style: { width: p * 100 + '%' } }), warn ? h('u', { style: { left: policy.soon_probability * 100 + '%' }, title: 'Early-warning level' }) : null), h('span', { class: 'pv mono' }, Math.round(p * 100) + ' %')); }),
      policy.soon_horizon_min ? h('div', { class: 'note', style: { marginTop: '6px' } }, `Early warning is issued at ≥ ${Math.round(policy.soon_probability * 100)} % within ${policy.soon_horizon_min} min (the tick).`) : null));

  // 4 ── moisture forecast (15 / 30 / 60 min, pump off)
  const mf = rec && rec.moisture_forecast;
  const s4 = sec(4, 'Moisture forecast', off ? empty('The AI is turned off.') : !rec ? empty('No assessment yet.') : !mf ? empty(pumpOn || rec.reason_code === 'watering_in_progress' ? 'Not produced while the pump is running (the forecast assumes it stays off).' : 'No forecast for the current state.') :
    h('div', {}, h('div', { class: 'fc-row' }, HORIZONS.map(k => { const v = mf[k]; if (v == null) return null; const d = cur != null ? v - cur : null; const low = prof && v <= prof.moisture_start_pct;
      return h('div', { class: 'fc' + (low ? ' low' : '') }, h('div', { class: 'note' }, 'in ' + k + ' min'), h('div', { class: 'fv mono' }, fmt(v, 1), h('small', {}, ' %')), h('div', { class: 'fd' }, d == null ? '' : (d < 0 ? '▼ ' : d > 0 ? '▲ ' : '= ') + fmt(Math.abs(d), 1) + ' vs now'), low ? h('div', { class: 'fl' }, 'at/below start') : null); })),
      h('div', { class: 'note', style: { marginTop: '8px' } }, rec.forecast_notice || 'The forecast assumes the pump will not run.')));

  // 5 ── recommendation
  const rel = rec && rec.reliability; const relCls = { OK: 'ok', LOW: 'warn', NONE: 'mute' }[rel] || 'mute';
  const s5 = sec(5, 'Recommendation', !rec ? empty(off ? 'The AI is turned off — only actual start/stop notifications are active.' : 'No assessment yet.') :
    h('div', {}, h('div', { style: { display: 'flex', gap: '8px', flexWrap: 'wrap', marginBottom: '8px' } }, chip(rec.is_actual_event ? 'lime' : 'mute', label(rec.type)), chip(rec.is_actual_event ? 'info' : 'mute', rec.is_actual_event ? 'Actual threshold event' : 'AI advice'), chip(relCls, 'Reliability: ' + (rel === 'NONE' ? 'none' : rel || '—'))),
      h('div', { class: 'ai-sentence' }, rec.reason || '—'), h('div', { class: 'note mono' }, 'reason_code: ' + (rec.reason_code || '—')),
      (rec.reliability_notes || []).length ? h('ul', { class: 'ai-notes' }, rec.reliability_notes.map(n => h('li', {}, n))) : null,
      h('div', { class: 'note', style: { marginTop: '6px' } }, 'Auto and Manual control are rule-based; this advice never switches the pump.')));

  // 6 ── data sufficiency (derived only from what the backend reports)
  const why = view && view.ai_reason, aiSt = view && view.ai_status, warnings = (view && view.warnings) || [];
  const verdict = key => {
    if (off) return ['mute', 'AI off', 'Turned off in Settings.'];
    if (!view) return st && !loaded ? ['bad', 'Models not loaded', 'Nothing can be assessed until the models load.'] : ['mute', 'Not assessed yet', 'The backend has not produced an assessment for this device.'];
    if (aiSt === 'unavailable') return ['bad', 'Models unavailable', why || ''];
    if (aiSt === 'error') return ['bad', 'Could not run', why || ''];
    if (aiSt === 'insufficient_data') return why === 'insufficient_history' ? ['warn', 'Not enough history', 'Needs valid readings reaching back 15 minutes without large gaps (the backend keeps the last 20 minutes).'] : why === 'sensor_data_unusable' ? ['warn', 'Sensor data unusable', 'The latest reading is stale or invalid.'] : ['warn', 'Reading not usable yet', 'The latest reading is incomplete or not yet recorded for the AI.'];
    if (aiSt === 'ok') { if (key === 'moisture_forecast_no_irrigation' && !mf) return ['ok', 'Sufficient', 'History is enough; the forecast is not produced while the pump is running.']; if (key === 'time_to_start' && !tts) return ['ok', 'Sufficient', 'History is enough; no estimate applies right now (' + (reason(rec && rec.reason_code) || 'not applicable').replace(/\.$/, '') + ').']; return ['ok', 'Sufficient', 'Enough recent history for a prediction.']; }
    return ['mute', 'Not verified', ''];
  };
  const s6 = sec(6, 'Data sufficiency', h('div', { class: 'ai-rows' }, MODELS.map(m => { const [c, t, d] = verdict(m.key); return h('div', { class: 'ai-row col' }, h('div', { class: 'ai-r start' }, h('span', { class: 'ai-t' }, m.label), chip(c, t)), d ? h('div', { class: 'note' }, d) : null); })),
    warnings.length ? h('div', { class: 'ai-warn' }, h('b', {}, 'Warnings from the models'), h('ul', {}, warnings.map(w => h('li', {}, w)))) : null);

  const notices = state.alerts.filter(a => a.category === 'notice' && /^AI_/.test(a.type)).map(a => h('div', { class: 'ai-notice' }, h('b', {}, cap(a.type)), ' ', a.message || ''));
  const foot = h('div', { class: 'note' }, (rec && rec.prototype_notice) || (st && st.data_source_note) || 'Prototype trained on simulator data; not validated under real agricultural conditions.');
  return [head, h('div', { class: 'ai-grid' }, s1, s2full, s3, s4, s5, s6), notices.length ? h('div', { style: { marginTop: '12px' } }, notices) : null, h('div', { style: { marginTop: '12px' } }, foot)];
}
