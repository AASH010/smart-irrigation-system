// Tiny SVG chart (no library): moisture line + area, threshold lines, hover tooltip.
const NS = 'http://www.w3.org/2000/svg';
const el = (n, a = {}, t) => { const e = document.createElementNS(NS, n); for (const [k, v] of Object.entries(a)) e.setAttribute(k, v); if (t != null) e.textContent = t; return e; };
export function drawMoisture(rows, thr, wide = false){
  const W = wide ? 1100 : 640, H = wide ? 320 : 300, m = { l: 38, r: 14, t: 14, b: 28 };
  const ys = rows.map(r => r.sensors.soil_moisture_pct); let lo = Math.min(...ys, thr ? thr.start : 100), hi = Math.max(...ys, thr ? thr.stop : 0);
  lo = Math.max(0, Math.floor((lo - 5) / 5) * 5); hi = Math.min(100, Math.ceil((hi + 5) / 5) * 5); if (hi - lo < 10) hi = lo + 10;
  const t0 = rows[0].timestamp, t1 = rows[rows.length - 1].timestamp || t0 + 1;
  const X = t => m.l + (t - t0) / Math.max(1, t1 - t0) * (W - m.l - m.r), Y = v => m.t + (1 - (v - lo) / (hi - lo)) * (H - m.t - m.b);
  const svg = el('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `Soil moisture over the last ${rows.length} readings, from ${ys[0].toFixed(1)} to ${ys[ys.length - 1].toFixed(1)} percent` });
  const defs = el('defs'); const g = el('linearGradient', { id: 'mg', x1: 0, y1: 0, x2: 0, y2: 1 }); g.append(el('stop', { offset: '0', 'stop-color': '#3b8f5b', 'stop-opacity': '.28' }), el('stop', { offset: '1', 'stop-color': '#3b8f5b', 'stop-opacity': '0' })); defs.append(g); svg.append(defs);
  for (let v = lo; v <= hi; v += (hi - lo) > 40 ? 20 : 5) { svg.append(el('line', { class: 'grid-l', x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v) }), el('text', { class: 'ax', x: m.l - 6, y: Y(v) + 4, 'text-anchor': 'end' }, v + '%')); }
  if (thr) { svg.append(el('rect', { class: 'band', x: m.l, width: W - m.l - m.r, y: Y(Math.min(hi, thr.stop)), height: Math.max(0, Y(Math.max(lo, thr.start)) - Y(Math.min(hi, thr.stop))) })); [thr.start, thr.stop].forEach(v => v >= lo && v <= hi && svg.append(el('line', { class: 'thr', x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v) }))); }
  const pts = rows.map(r => [X(r.timestamp), Y(r.sensors.soil_moisture_pct)]); const d = pts.map((p, i) => (i ? 'L' : 'M') + p[0].toFixed(1) + ' ' + p[1].toFixed(1)).join('');
  svg.append(el('path', { class: 'area', d: d + `L${pts[pts.length - 1][0]} ${H - m.b}L${pts[0][0]} ${H - m.b}Z` }), el('path', { class: 'line', d }));
  const tf = t => new Date(t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  svg.append(el('text', { class: 'ax', x: m.l, y: H - 8 }, tf(t0)), el('text', { class: 'ax', x: W - m.r, y: H - 8, 'text-anchor': 'end' }, tf(t1)));
  const dot = el('circle', { r: 5, fill: '#fff', stroke: '#3b8f5b', 'stroke-width': 2.5, visibility: 'hidden' }); const tt = el('g', { class: 'tt', visibility: 'hidden' });
  const tb = el('rect', { rx: 8, width: 132, height: 40, fill: '#10211a' }), t1l = el('text', { x: 10, y: 17, fill: '#fff', 'font-size': 12, 'font-weight': 600 }), t2l = el('text', { x: 10, y: 33, fill: '#b9c7bd', 'font-size': 11 }); tt.append(tb, t1l, t2l); svg.append(dot, tt);
  svg.addEventListener('pointermove', e => { const r = svg.getBoundingClientRect(); const x = (e.clientX - r.left) / r.width * W; let bi = 0, bd = 1e9; pts.forEach((p, i) => { const dd = Math.abs(p[0] - x); if (dd < bd) { bd = dd; bi = i; } });
    const p = pts[bi]; dot.setAttribute('cx', p[0]); dot.setAttribute('cy', p[1]); dot.setAttribute('visibility', 'visible'); t1l.textContent = ys[bi].toFixed(1) + ' % moisture'; t2l.textContent = new Date(rows[bi].timestamp * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' });
    tt.setAttribute('transform', `translate(${Math.min(W - 140, Math.max(m.l, p[0] - 66))},${Math.max(2, p[1] - 52)})`); tt.setAttribute('visibility', 'visible'); });
  svg.addEventListener('pointerleave', () => { dot.setAttribute('visibility', 'hidden'); tt.setAttribute('visibility', 'hidden'); });
  return svg;
}
