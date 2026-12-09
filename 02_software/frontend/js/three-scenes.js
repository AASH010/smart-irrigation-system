// Procedural Three.js scenes (no external model files). Three.js is loaded from ./vendor/three.module.js (see README: `npm run vendor`).
// If WebGL or the library is missing, a labelled fallback is shown instead — never an empty box.
import { h } from './ui.js';
let THREE = null, loadErr = null;
async function lib(){ if (THREE || loadErr) return THREE; try { THREE = await import('../vendor/three.module.js'); } catch (e) { loadErr = e; } return THREE; }
const C = { forest: 0x0b2d21, forest2: 0x1c5240, lime: 0xb6f24a, cream: 0xf4f1e6, sage: 0xc6cdaa, ok: 0x3b8f5b, warn: 0xd99a1e, bad: 0xc8402f, unk: 0x8a958e };
const TONE = t => ({ ok: C.ok, warn: C.warn, bad: C.bad }[t] || C.unk);

export function createViewport({ kind, ghost, tone = 'unk', fallbackImg, fallbackNote }){
  const el = h('div', { class: 'viewport', role: 'img', 'aria-label': ghost + ' 3D model. Drag to rotate.' });
  if (ghost) el.append(h('div', { class: 'vp-ghost', 'aria-hidden': 'true' }, ghost));
  const fb = note => { el.append(h('div', { class: 'vp-fallback' }, h('div', {}, fallbackImg ? h('img', { src: fallbackImg, alt: 'AeroSoil wiring diagram' }) : null, h('p', { style: { margin: '10px 0 0', color: 'rgba(244,241,230,.8)', fontSize: '14px' } }, note || fallbackNote || '3D view unavailable.')))); };
  let api = { destroy(){}, setTone(){} }, dead = false;
  (async () => {
    const T = await lib(); if (dead) return;
    if (!T) { fb('The 3D library is not installed. Run “npm run vendor” in the frontend folder (needs internet once). Showing the wiring diagram instead.'); return; }
    let renderer; try { const probe = document.createElement('canvas'); if (!(probe.getContext('webgl2') || probe.getContext('webgl'))) throw new Error('no webgl'); renderer = new T.WebGLRenderer({ antialias: true, alpha: true }); } catch { fb('WebGL is not available in this browser.'); return; }
    el.append(renderer.domElement); renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    const scene = new T.Scene(), cam = new T.PerspectiveCamera(38, 4 / 3, .1, 100); cam.position.set(0, 2.2, 7.5); cam.lookAt(0, 0, 0);
    scene.add(new T.AmbientLight(0xffffff, .75)); const d = new T.DirectionalLight(0xffffff, 1.4); d.position.set(4, 6, 5); scene.add(d); const p = new T.PointLight(C.lime, 1.2, 20); p.position.set(-4, 2, 3); scene.add(p);
    const group = new T.Group(); scene.add(group); const anim = []; const toned = [];
    const mat = (c, o = {}) => new T.MeshStandardMaterial({ color: c, roughness: .55, metalness: .15, ...o });
    const box = (w, hh, dd, c, x = 0, y = 0, z = 0, o) => { const m = new T.Mesh(new T.BoxGeometry(w, hh, dd), mat(c, o)); m.position.set(x, y, z); group.add(m); return m; };
    const led = (x, y, z, r = .06) => { const m = new T.Mesh(new T.SphereGeometry(r, 16, 12), new T.MeshStandardMaterial({ color: TONE(tone), emissive: TONE(tone), emissiveIntensity: 1.1 })); m.position.set(x, y, z); group.add(m); toned.push(m); return m; };
    BUILD[kind](T, { group, box, led, mat, anim, scene, C });
    const size = () => { const r = el.getBoundingClientRect(); const w = Math.max(10, r.width), hh = Math.max(10, r.height); renderer.setSize(w, hh, false); cam.aspect = w / hh; cam.updateProjectionMatrix(); };
    size(); const ro = new ResizeObserver(size); ro.observe(el);
    // drag to rotate (pointer capture: keeps rotating when the pointer leaves); idle spin unless reduced motion
    let rx = .35, ry = -.5, vx = 0, vy = 0, drag = false, lx = 0, ly = 0, idle = !matchMedia('(prefers-reduced-motion: reduce)').matches;
    el.addEventListener('pointerdown', e => { if (drag) return; drag = true; lx = e.clientX; ly = e.clientY; el.setPointerCapture(e.pointerId); idle = false; });
    el.addEventListener('pointermove', e => { if (!drag) return; vy = (e.clientX - lx) * .01; vx = (e.clientY - ly) * .01; ry += vy; rx = Math.max(-1.2, Math.min(1.2, rx + vx)); lx = e.clientX; ly = e.clientY; });
    const up = () => { drag = false; }; el.addEventListener('pointerup', up); el.addEventListener('pointercancel', up);
    el.addEventListener('keydown', e => { if (e.key === 'ArrowLeft') ry -= .15; if (e.key === 'ArrowRight') ry += .15; if (e.key === 'ArrowUp') rx -= .1; if (e.key === 'ArrowDown') rx += .1; }); el.tabIndex = 0;
    let raf = 0, t0 = performance.now(), visible = true; const io = new IntersectionObserver(es => { visible = es[0].isIntersecting; }); io.observe(el);
    const loop = now => { raf = requestAnimationFrame(loop); if (!visible || document.hidden) return; const t = (now - t0) / 1000; if (idle && !drag) ry += .004; group.rotation.set(rx, ry, 0); anim.forEach(f => f(t)); renderer.render(scene, cam); };
    raf = requestAnimationFrame(loop);
    api = { setTone(t){ toned.forEach(m => { m.material.color.setHex(TONE(t)); m.material.emissive.setHex(TONE(t)); }); },
      destroy(){ cancelAnimationFrame(raf); ro.disconnect(); io.disconnect(); scene.traverse(o => { if (o.geometry) o.geometry.dispose(); if (o.material) [].concat(o.material).forEach(m => m.dispose()); }); renderer.dispose(); renderer.forceContextLoss && renderer.forceContextLoss(); renderer.domElement.remove(); } };
  })();
  el.append(h('div', { class: 'vp-hint' }, 'Drag to rotate'));
  return { el, setTone: t => api.setTone(t), destroy(){ dead = true; api.destroy(); } };
}

const BUILD = {
  esp32(T, { group, box, led, anim, C }){   // ESP32 dev board: board, ESP-WROOM-32 module + antenna, headers, CP2102, USB, EN/BOOT buttons
    box(2.0, .08, 4.0, 0x15251f, 0, 0, 0); box(1.35, .12, 1.7, 0xd9dde0, 0, .1, -1.0, { metalness: .6, roughness: .35 }); box(1.35, .02, .5, 0x0b2d21, 0, .17, -2.0);
    for (let i = 0; i < 6; i++) box(.9, .025, .05, 0xb6f24a, 0, .19, -2.0 + (i % 2 ? .12 : -.12) + i * .0);   // antenna meander (stylised)
    for (const s of [-1, 1]) for (let i = 0; i < 15; i++) box(.1, .22, .1, 0xc9a24a, s * .93, .12, -1.5 + i * .22);
    box(.5, .1, .5, 0x222a2e, 0, .09, .8); box(.7, .28, .6, 0xcfd3d6, 0, .16, 1.85, { metalness: .7, roughness: .3 }); box(.28, .14, .28, 0x333, -.6, .1, 1.25); box(.28, .14, .28, 0x333, .6, .1, 1.25);
    led(.6, .2, .45); anim.push(t => { group.children.forEach(() => 0); });
  },
  neural(T, { group, led, mat, anim }){      // procedural neural network: 4 layers, connections, travelling pulses
    const layers = [4, 6, 6, 3], pts = []; layers.forEach((n, li) => { const col = []; for (let i = 0; i < n; i++) { const m = new T.Mesh(new T.SphereGeometry(.14, 20, 16), mat(li === 3 ? C.lime : C.cream, { emissive: li === 3 ? C.lime : C.forest2, emissiveIntensity: .5 })); const v = new T.Vector3((li - 1.5) * 1.6, (i - (n - 1) / 2) * .62, 0); m.position.copy(v); group.add(m); col.push(v); } pts.push(col); });
    const lp = []; for (let l = 0; l < pts.length - 1; l++) pts[l].forEach(a => pts[l + 1].forEach(b => lp.push(a, b))); const lines = new T.LineSegments(new T.BufferGeometry().setFromPoints(lp), new T.LineBasicMaterial({ color: C.sage, transparent: true, opacity: .35 })); group.add(lines);
    const pulses = []; for (let i = 0; i < 14; i++) { const m = new T.Mesh(new T.SphereGeometry(.06, 10, 8), new T.MeshBasicMaterial({ color: C.lime })); group.add(m); pulses.push({ m, seg: (Math.random() * (lp.length / 2)) | 0, off: Math.random() }); }
    anim.push(t => pulses.forEach(p => { const f = (t * .6 + p.off) % 1; const a = lp[p.seg * 2], b = lp[p.seg * 2 + 1]; p.m.position.lerpVectors(a, b, f); if (f < .02) p.seg = (Math.random() * (lp.length / 2)) | 0; })); led(2.6, 1.6, 0);
  },
  mqtt(T, { group, led, mat, anim, box }){   // MQTT broker / network gateway: central hub, orbit ring, client nodes, message packets
    const hub = new T.Mesh(new T.IcosahedronGeometry(.8, 1), mat(C.forest2, { emissive: C.forest2, emissiveIntensity: .5, flatShading: true })); group.add(hub);
    const ring = new T.Mesh(new T.TorusGeometry(1.35, .03, 12, 80), mat(C.lime, { emissive: C.lime, emissiveIntensity: .8 })); ring.rotation.x = Math.PI / 2; group.add(ring);
    const names = 5, nodes = []; for (let i = 0; i < names; i++) { const a = i / names * Math.PI * 2, v = new T.Vector3(Math.cos(a) * 2.4, (i % 2 ? .5 : -.5), Math.sin(a) * 2.4); const n = new T.Mesh(new T.BoxGeometry(.5, .35, .5), mat(C.cream)); n.position.copy(v); group.add(n); nodes.push(v);
      group.add(new T.Line(new T.BufferGeometry().setFromPoints([new T.Vector3(0, 0, 0), v]), new T.LineBasicMaterial({ color: C.sage, transparent: true, opacity: .5 }))); }
    const pk = nodes.map((v, i) => { const m = new T.Mesh(new T.SphereGeometry(.07, 10, 8), new T.MeshBasicMaterial({ color: C.lime })); group.add(m); return { m, v, off: i / names }; });
    anim.push(t => { ring.rotation.z = t * .6; hub.rotation.y = t * .4; pk.forEach(p => { const f = (t * .5 + p.off) % 1; p.m.position.copy(p.v).multiplyScalar(f < .5 ? 1 - f * 2 : (f - .5) * 2); }); }); led(0, 1.3, 0, .09);
  },
  database(T, { group, led, mat, anim }){    // database server: stacked disks (platters) in a rack with status LEDs
    for (let i = 0; i < 4; i++) { const c = new T.Mesh(new T.CylinderGeometry(1.2, 1.2, .5, 48), mat(i % 2 ? C.forest2 : C.cream, { metalness: .3 })); c.position.y = (i - 1.5) * .72; group.add(c); const r = new T.Mesh(new T.TorusGeometry(1.2, .025, 8, 64), mat(C.lime, { emissive: C.lime, emissiveIntensity: .9 })); r.rotation.x = Math.PI / 2; r.position.y = (i - 1.5) * .72 + .26; group.add(r); anim.push(t => { r.material.emissiveIntensity = .5 + .5 * Math.sin(t * 2 + i); }); }
    led(1.0, 2.2, 0, .08);
  },
};
