// Hash router with a single page-transition system (fade + 8px rise). Route guard: mock session flag.
import { LS } from './config.js';
import { start as startPolling } from './store.js';
const routes = {}; let current = null; let busy = false;
export function register(name, loader){ routes[name] = loader; }
export function navigate(path){ location.hash = '#' + path; }
export function parse(){ const raw = location.hash.replace(/^#/, '') || '/'; const [p, q] = raw.split('?'); return { name: p.replace(/^\//, '') || 'landing', params: Object.fromEntries(new URLSearchParams(q || '')) }; }
const PUBLIC = new Set(['landing', 'login']);
export function loggedIn(){ return sessionStorage.getItem(LS.session) === '1'; }
export async function render(){
  if (busy) return; busy = true;
  try {
    let { name, params } = parse();
    if (!routes[name]) name = 'landing';
    if (!PUBLIC.has(name) && !loggedIn()) { location.replace('#/login'); name = 'login'; params = {}; }
    if (!PUBLIC.has(name)) startPolling();
    const root = document.getElementById('root');
    if (current) { const old = root.firstElementChild; if (old) { old.classList.add('page-leave'); await new Promise(r => setTimeout(r, 160)); } try { current.destroy && current.destroy(); } catch (e) { console.error(e); } }
    const mod = await routes[name]();
    const view = await mod.mount({ params, root });
    root.replaceChildren(view.el); view.el.classList.add('page-enter'); current = view; window.scrollTo(0, 0);
    document.title = (name === 'landing' ? 'AeroSoil' : 'AeroSoil · ' + name.charAt(0).toUpperCase() + name.slice(1));
    view.afterMount && view.afterMount();
  } finally { busy = false; const n = parse().name; if (current && n !== current.name && routes[n]) queueMicrotask(render); }
}
window.addEventListener('hashchange', () => render());
