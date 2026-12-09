import { h } from '../ui.js';
import { navigate } from '../router.js';
// Landing: the supplied LOOP video fills the stage until the user clicks anywhere (Scenario 1.png).
export function mount(){
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const fallback = h('img', { class: 'fallback', src: 'assets/AEROSOIL_Droplet_Impact_loop.gif', alt: '', hidden: true });
  const video = h('video', { src: 'assets/AEROSOIL_Droplet_Impact_loop.mp4', autoplay: true, muted: true, loop: true, playsinline: true, 'aria-hidden': 'true' });
  video.muted = true; video.loop = true;
  const swap = () => { video.remove(); fallback.hidden = false; };       // video failed → the supplied GIF loop
  video.addEventListener('error', swap);
  video.play && video.play().catch(() => { /* autoplay blocked: the first frame / GIF is enough */ });
  const el = h('div', { class: 'stage landing', role: 'button', tabindex: '0', 'aria-label': 'Enter AeroSoil. Click anywhere, or press Enter.' }, video, fallback, h('div', { class: 'hint' }, 'Click anywhere to continue'));
  let gone = false;
  const go = () => { if (gone) return; gone = true; el.classList.add('leaving'); setTimeout(() => navigate('/login'), reduce ? 0 : 380); };
  el.addEventListener('click', go);
  el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
  return { el, name: 'landing', afterMount: () => el.focus({ preventScroll: true }), destroy(){ video.pause && video.pause(); } };
}
