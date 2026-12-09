import { h } from '../ui.js';
import { buildShell } from '../shell.js';
import { createSettings } from '../settingsform.js';
export async function mount(){
  const shell = buildShell('settings'); const s = createSettings({ mode: 'page' });
  const warn = e => { if (s.isDirty()) { e.preventDefault(); e.returnValue = ''; } }; window.addEventListener('beforeunload', warn);
  shell.content.append(h('div', { class: 'page-head' }, h('h1', {}, 'Settings'), h('p', {}, 'Everything is a toggle, slider or field — no raw configuration files.')), s.catbar, s.root, s.bar);
  return { el: shell.root, name: 'settings', destroy(){ window.removeEventListener('beforeunload', warn); s.destroy(); shell.destroy(); } };
}
