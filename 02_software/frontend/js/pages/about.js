import { h } from '../ui.js';
import { buildShell } from '../shell.js';
import { createViewport } from '../three-scenes.js';
// Scroll-driven presentation, five sections. The separate "About-page prompt" named in the scenario was NOT supplied, so the
// structure follows the five section names the scenario lists, and every fact comes from the repo or the wiring diagram.
const SECTIONS = ['Introduction', 'System journey', 'Hardware', 'Software', 'Artificial intelligence'];
export async function mount(){
  const shell = buildShell('about'); const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches; let vp = null;
  const sec = (id, ...kids) => h('section', { class: 'about-sec', id: 'a-' + id, 'data-i': SECTIONS.findIndex(s => s.toLowerCase().startsWith(id)) }, ...kids);
  const rv = (tag, a, ...k) => h(tag, { ...a, class: ((a && a.class) || '') + ' reveal' }, ...k);
  const step = (n, t, d) => rv('div', { class: 'card', style: { display: 'flex', gap: '14px', alignItems: 'flex-start' } }, h('span', { class: 'chip lime', style: { flex: 'none' } }, String(n)), h('div', {}, h('div', { style: { fontWeight: 650 } }, t), h('div', { class: 'note', style: { fontSize: '14px' } }, d)));
  vp = createViewport({ kind: 'esp32', ghost: 'ESP32', tone: 'unk', fallbackImg: 'assets/wiring_diagram.png', fallbackNote: 'Circuit reference' });
  const wrap = h('div', { class: 'about' },
    sec('intro', rv('div', { class: 'chip lime', style: { alignSelf: 'flex-start' } }, 'AeroSoil'), rv('h2', {}, 'Water the soil only when it asks.'), rv('p', { class: 'lead' }, 'AeroSoil is a smart irrigation system: an ESP32 station reads the soil, a backend validates and stores every reading, rules decide when the pump may run, and an AI model forecasts when watering will be needed.'),
      rv('div', { style: { display: 'flex', gap: '10px', flexWrap: 'wrap' } }, h('a', { class: 'btn primary', href: '#/dashboard' }, 'Open the dashboard'), h('button', { class: 'btn', onclick: () => go(1) }, 'See how it works'))),
    sec('system', rv('h2', {}, 'From soil to pump and back.'), h('div', { class: 'grid', style: { gridTemplateColumns: 'repeat(auto-fit,minmax(240px,1fr))', maxWidth: '1100px' } },
      step(1, 'Sense', 'The soil sensor reports moisture, temperature, EC, pH and N-P-K over RS485 / Modbus.'), step(2, 'Publish', 'The ESP32 sends each reading to the MQTT broker as validated telemetry.'), step(3, 'Validate & store', 'The backend checks every message against the v2 schema and keeps raw, valid and repaired data apart.'),
      step(4, 'Decide', 'Auto mode applies the plant-profile thresholds. In Manual mode you get a notification; Manual Assist steps in after a grace time.'), step(5, 'Act safely', 'One pump controller applies freshness, runtime, cool-down and emergency-stop rules, then waits for the ESP32 to confirm.'), step(6, 'Learn', 'The AI forecasts time-to-start and moisture and explains its reliability. It advises; it never switches the pump by itself.'))),
    sec('hardware', rv('h2', {}, 'A small station, wired plainly.'), h('div', { class: 'hw-stage', style: { alignItems: 'center', maxWidth: '1100px' } }, rv('div', {}, vp.el),
      rv('div', {}, h('p', { class: 'lead' }, 'An ESP32 dev board reads an SN-3002-TR-ECTH soil sensor through a MAX485 module, shows values on a 0.91″ OLED, and switches a 12 V pump through a relay with a flyback diode.'),
        h('dl', { class: 'kvlist', style: { margin: '14px 0' } }, [['RS485 RO / DI / DE+RE', 'GPIO16 / GPIO17 / GPIO4'], ['OLED I²C (0x3C)', 'SDA GPIO21 · SCL GPIO22'], ['Relay input', 'GPIO25, 10 kΩ pull-down'], ['Power', '12 V supply → 5 V buck → ESP32 VIN + relay']].map(([a, b]) => [h('dt', {}, a), h('dd', {}, b)])),
        h('p', { class: 'note' }, 'Pins are read from the supplied wiring diagram and 01_hardware/circuits/pinmap.json, which agree. Nothing here has been measured on a real board.')))),
    sec('software', rv('h2', {}, 'A backend that tells the truth.'), rv('p', { class: 'lead' }, 'Telemetry arrives over MQTT, is validated, stored and traced. A FastAPI service exposes it with pump control, settings, alerts, AI and the audit log.'),
      h('div', { class: 'grid', style: { gridTemplateColumns: 'repeat(auto-fit,minmax(220px,1fr))', maxWidth: '1100px' } }, [['Single pump path', 'Every command is validated, published, and only “confirmed” when the ESP32 reports the new state.'], ['Honest status', 'Commanded, reported and confirmed state are shown separately; unknown stays unknown.'], ['Full audit trail', 'Each incoming message gets a lineage record; each decision is logged.'], ['Safe by default', 'No default plant profile: pump ON and Auto are refused until you save one.']].map(([t, d]) => rv('div', { class: 'card' }, h('div', { style: { fontWeight: 650, marginBottom: '4px' } }, t), h('div', { class: 'note', style: { fontSize: '14px' } }, d)))),
      rv('p', {}, h('a', { class: 'btn', href: '#/structure?open=software' }, 'Explore the software structure'))),
    sec('artificial', rv('h2', {}, 'Advice, not authority.'), rv('p', { class: 'lead' }, 'Two models run on recent valid readings: one estimates how long until the watering threshold is reached, the other forecasts moisture if the pump stays off. A rule-based policy turns that into a recommendation with a reliability rating.'),
      rv('div', { class: 'card alert-warn', style: { maxWidth: '720px' } }, h('b', {}, 'Prototype. '), 'The models were trained and evaluated on simulator data, not validated under real agricultural conditions. Auto and Manual control never depend on them.'),
      rv('p', {}, h('a', { class: 'btn primary', href: '#/health?tab=ai' }, 'See AI health')))
  );
  // scroll reveal + progress
  const prog = h('div', { class: 'about-prog' }, h('button', { onclick: () => go(cur - 1) }, '← Previous'), h('div', { class: 'seg-p' }, SECTIONS.map((s, i) => h('i', { title: s, onclick: () => go(i), style: { cursor: 'pointer' } }))), h('span', { class: 'note', id: 'ap-l' }), h('button', { onclick: () => go(cur + 1) }, 'Next →'));
  let cur = 0; const secs = () => [...wrap.querySelectorAll('.about-sec')];
  function go(i){ const s = secs()[Math.max(0, Math.min(SECTIONS.length - 1, i))]; s && s.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth' }); }
  function mark(i){ cur = i; prog.querySelectorAll('.seg-p i').forEach((e, k) => e.classList.toggle('on', k <= i)); prog.querySelector('#ap-l').textContent = (i + 1) + ' / ' + SECTIONS.length + ' · ' + SECTIONS[i]; }
  const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add('in'); } }), { threshold: .15 });
  const io2 = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) mark(Number(e.target.dataset.i)); }), { threshold: .5 });
  shell.content.style.padding = '0'; shell.content.style.maxWidth = 'none'; shell.content.append(wrap, prog);
  requestAnimationFrame(() => { wrap.querySelectorAll('.reveal').forEach(e => reduce ? e.classList.add('in') : io.observe(e)); secs().forEach(s => io2.observe(s)); mark(0); });
  return { el: shell.root, name: 'about', destroy(){ io.disconnect(); io2.disconnect(); vp && vp.destroy(); shell.destroy(); } };
}
