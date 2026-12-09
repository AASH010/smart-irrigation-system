import { h, icon } from '../ui.js';
import { navigate } from '../router.js';
import { MOCK_USER, MOCK_PASS, LS } from '../config.js';
// Mock login: credentials are checked in the browser only (see config.js). Do not mistake this for security.
export function mount(){
  const user = h('input', { class: 'inp', id: 'u', name: 'username', autocomplete: 'username', autocapitalize: 'off', spellcheck: 'false', required: true });
  const pass = h('input', { class: 'inp', id: 'p', name: 'password', type: 'password', autocomplete: 'current-password', required: true });
  const eye = h('button', { type: 'button', 'aria-label': 'Show password', onclick: () => { const s = pass.type === 'password'; pass.type = s ? 'text' : 'password'; eye.setAttribute('aria-label', s ? 'Hide password' : 'Show password'); eye.replaceChildren(icon(s ? 'eyeoff' : 'eye', 20)); } }, icon('eye', 20));
  const err = h('div', { class: 'form-err', role: 'alert' });
  const btn = h('button', { class: 'btn-lime', type: 'submit', disabled: true }, 'Sign in');
  const sync = () => { btn.disabled = !(user.value.trim() && pass.value); err.textContent = ''; };
  user.addEventListener('input', sync); pass.addEventListener('input', sync);
  const form = h('form', { class: 'login-card f-dark', novalidate: true, onsubmit: async e => {
    e.preventDefault(); if (btn.disabled) return;
    btn.disabled = true; btn.replaceChildren(h('span', { class: 'spinner' }), ' Signing in');
    await new Promise(r => setTimeout(r, 450));                      // visible loading state; there is no backend call to wait for
    if (user.value.trim() === MOCK_USER && pass.value === MOCK_PASS) {
      sessionStorage.setItem(LS.session, '1'); const first = !localStorage.getItem(LS.onboarded);
      form.closest('.stage').classList.add('leaving'); setTimeout(() => navigate('/onboarding' + (first ? '' : '?returning=1')), 380);
    } else { err.textContent = 'Wrong username or password.'; btn.replaceChildren('Sign in'); btn.disabled = false; pass.select(); form.animate([{ transform: 'translateX(0)' }, { transform: 'translateX(-6px)' }, { transform: 'translateX(5px)' }, { transform: 'none' }], { duration: 280, easing: 'cubic-bezier(.23,1,.32,1)' }); }
  } },
    h('h1', {}, 'Welcome back'), h('p', { class: 'sub' }, 'Sign in to monitor and control your irrigation.'),
    h('div', {}, h('label', { for: 'u' }, 'Username'), user), h('div', {}, h('label', { for: 'p' }, 'Password'), h('div', { class: 'pw' }, pass, eye)), err, btn);
  const bgv = h('video', { src: 'assets/AEROSOIL_Droplet_Impact_loop.mp4', autoplay: true, muted: true, loop: true, playsinline: true, 'aria-hidden': 'true' }); bgv.muted = true;
  bgv.addEventListener('error', () => bgv.remove()); bgv.play && bgv.play().catch(() => {});
  const el = h('div', { class: 'stage' }, h('div', { class: 'login-bg' }, bgv),
    h('div', { class: 'login-wrap' }, h('div', { class: 'logo-shimmer' }, h('img', { src: 'assets/AeroSoil_Logo_transparent.png', alt: 'AeroSoil' })), form));
  return { el, name: 'login', afterMount: () => user.focus({ preventScroll: true }), destroy(){ bgv.pause && bgv.pause(); } };
}
