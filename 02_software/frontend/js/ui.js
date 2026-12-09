// DOM helpers, custom icon set (one 1.7px outline style, droplet motif), dialogs, tooltips.
// Native replaceChildren() renders null/false as the text "null"/"false" and does not flatten arrays; make it behave like h().
if (!Element.prototype.__aeroPatched) {
  const orig = Element.prototype.replaceChildren;
  Element.prototype.replaceChildren = function (...kids) { return orig.apply(this, kids.flat(Infinity).filter(c => c != null && c !== false).map(c => c.nodeType ? c : document.createTextNode(String(c)))); };
  Element.prototype.__aeroPatched = true;
}
export function h(tag, attrs, ...kids){
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === 'class') el.className = v; else if (k === 'html') el.innerHTML = v;
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat(Infinity)) if (c != null && c !== false) el.append(c.nodeType ? c : document.createTextNode(c));
  return el;
}
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c]));
const P = {
  structure:'<circle cx="5" cy="6" r="2.4"/><circle cx="19" cy="6" r="2.4"/><circle cx="12" cy="18" r="2.4"/><path d="M7.2 7l3.6 9M16.8 7l-3.6 9M7.4 6h9.2"/>',
  health:'<path d="M12 3.5c3.2 3.8 5.5 6.6 5.5 9.6a5.5 5.5 0 1 1-11 0c0-3 2.3-5.8 5.5-9.6z"/><path d="M8.6 13.2h2l1.1-2.2 1.6 4 1.1-1.8h1.5"/>',
  log:'<rect x="4.5" y="3.5" width="15" height="17" rx="3"/><path d="M8 8.5h8M8 12h8M8 15.5h5"/>',
  settings:'<path d="M5 7h9M18 7h1M5 17h1M10 17h9"/><circle cx="16" cy="7" r="2.2"/><circle cx="8" cy="17" r="2.2"/>',
  about:'<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5"/><circle cx="12" cy="7.8" r=".6" fill="currentColor"/>',
  dash:'<rect x="4" y="4" width="7" height="8" rx="2"/><rect x="13" y="4" width="7" height="5" rx="2"/><rect x="13" y="11" width="7" height="9" rx="2"/><rect x="4" y="14" width="7" height="6" rx="2"/>',
  panel:'<rect x="3.5" y="4.5" width="17" height="15" rx="3"/><path d="M9 4.5v15"/>',
  menu:'<path d="M4 7h16M4 12h16M4 17h16"/>',
  hand:'<path d="M8 12V6.5a1.5 1.5 0 0 1 3 0V11m0-1.5a1.5 1.5 0 0 1 3 0V11m0-.5a1.5 1.5 0 0 1 3 0V15a5 5 0 0 1-5 5h-1a5 5 0 0 1-4-2L4.7 14.5a1.5 1.5 0 0 1 2.3-1.9L8 14"/>',
  assist:'<path d="M12 3l1.8 4.7L18.5 9l-4.7 1.8L12 15.5l-1.8-4.7L5.5 9l4.7-1.3z"/><path d="M18 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>',
  auto:'<path d="M20 12a8 8 0 1 1-2.3-5.7"/><path d="M20 4v4h-4"/>',
  drop:'<path d="M12 3.5c3.2 3.8 5.5 6.6 5.5 9.6a5.5 5.5 0 1 1-11 0c0-3 2.3-5.8 5.5-9.6z"/>',
  eye:'<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
  eyeoff:'<path d="M3 3l18 18M10.6 6a9 9 0 0 1 1.4-.1C18 5.9 21.5 12 21.5 12a16 16 0 0 1-3 3.7M6.3 7.8A16 16 0 0 0 2.5 12S6 18.1 12 18.1c1.2 0 2.3-.3 3.3-.7"/>',
  check:'<path d="M5 12.5l4.5 4.5L19 7.5"/>', x:'<path d="M6 6l12 12M18 6L6 18"/>', alert:'<path d="M12 4l9 15.5H3z"/><path d="M12 10v4.5"/><circle cx="12" cy="17" r=".6" fill="currentColor"/>',
  chip:'<rect x="6" y="6" width="12" height="12" rx="2.5"/><path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/>',
  chev:'<path d="M9 6l6 6-6 6"/>', back:'<path d="M15 6l-6 6 6 6"/>', refresh:'<path d="M20 11a8 8 0 0 0-14.5-3.5M4 5v4h4M4 13a8 8 0 0 0 14.5 3.5M20 19v-4h-4"/>', stop:'<rect x="6" y="6" width="12" height="12" rx="3"/>',
};
export function icon(name, size = 22){ const s = document.createElementNS('http://www.w3.org/2000/svg','svg'); s.setAttribute('viewBox','0 0 24 24'); s.setAttribute('width',size); s.setAttribute('height',size); s.setAttribute('fill','none'); s.setAttribute('stroke','currentColor'); s.setAttribute('stroke-width','1.7'); s.setAttribute('stroke-linecap','round'); s.setAttribute('stroke-linejoin','round'); s.setAttribute('aria-hidden','true'); s.innerHTML = P[name] || ''; return s; }
// ---- dialogs (focus-trapped by <dialog>) ----
export function confirmDialog({ title, body, confirmLabel = 'Confirm', danger = false, cancelLabel = 'Cancel' }){
  return new Promise(resolve => {
    const d = h('dialog', { class: 'dlg', 'aria-labelledby': 'dlg-t' });
    const done = v => { d.close(); d.remove(); resolve(v); };
    d.append(h('div', { class: 'in' }, h('h3', { id: 'dlg-t' }, title), h('p', {}, body),
      h('div', { class: 'row' }, h('button', { class: 'btn', onclick: () => done(false) }, cancelLabel), h('button', { class: 'btn ' + (danger ? 'danger' : 'primary'), onclick: () => done(true) }, confirmLabel))));
    d.addEventListener('cancel', e => { e.preventDefault(); done(false); });
    document.body.append(d); d.showModal();
  });
}
export function infoDialog(title, ...content){
  const d = h('dialog', { class: 'dlg' }); d.append(h('div', { class: 'in' }, h('h3', {}, title), h('div', {}, content), h('div', { class: 'row', style: { marginTop: '14px' } }, h('button', { class: 'btn primary', onclick: () => { d.close(); d.remove(); } }, 'Close'))));
  document.body.append(d); d.showModal();
}
// ---- toasts (small status feedback, bottom-left) ----
let toastHost;
export function toast(msg, kind = 'info'){
  if (!toastHost) { toastHost = h('div', { style: { position:'fixed', left:'16px', bottom:'16px', zIndex:90, display:'flex', flexDirection:'column', gap:'8px' }, role:'status', 'aria-live':'polite' }); document.body.append(toastHost); }
  const c = { ok:'#1f6a3d', bad:'#972e21', info:'#10211a', warn:'#8a5d06' }[kind] || '#10211a';
  const t = h('div', { class: 'pop', style: { borderLeft: '5px solid ' + c, padding: '10px 14px', maxWidth: '360px' } }, msg);
  toastHost.append(t); setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 220); }, kind === 'bad' ? 6500 : 3500);
}
// ---- sidebar tooltips: names shown when collapsed; skip delay once one is open ----
export function attachTip(el, text){
  let tip = document.querySelector('.tip'); if (!tip) { tip = h('div', { class: 'tip', role: 'tooltip' }); document.body.append(tip); }
  let tm; const show = () => { const r = el.getBoundingClientRect(); tip.textContent = text(); tip.style.left = (r.right + 10) + 'px'; tip.style.top = (r.top + r.height/2 - 16) + 'px'; tip.classList.add('on'); };
  const hide = () => { clearTimeout(tm); tip.classList.remove('on'); };
  el.addEventListener('mouseenter', () => { if (!text()) return; clearTimeout(tm); tm = setTimeout(show, tip.classList.contains('on') ? 0 : 250); });
  el.addEventListener('mouseleave', hide); el.addEventListener('blur', hide); el.addEventListener('click', hide);
}
export const fmt = (v, d = 1) => v == null || Number.isNaN(v) ? '—' : Number(v).toFixed(d);
export function fmtTime(sec){ return sec == null ? '—' : new Date(sec * 1000).toLocaleString([], { month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit' }); }
