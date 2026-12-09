// Frontend configuration. Nothing here is a backend secret.
export const DEFAULTS = { apiBase: 'http://127.0.0.1:8000', apiToken: '', pollMs: { fast: 3000, mid: 5000, slow: 15000 } };
// MOCK LOGIN (Scenario §3.2 / task prompt): frontend-only, no backend call. NOT real security.
export const MOCK_USER = 'admin';
export const MOCK_PASS = '123456';
export const LS = { session: 'aerosoil.session', onboarded: 'aerosoil.onboarded', api: 'aerosoil.apiBase', token: 'aerosoil.apiToken', sidebar: 'aerosoil.sidebarCollapsed' };
export function getApiBase(){ return (localStorage.getItem(LS.api) || DEFAULTS.apiBase).replace(/\/+$/,''); }
export function getToken(){ return localStorage.getItem(LS.token) || DEFAULTS.apiToken; }
