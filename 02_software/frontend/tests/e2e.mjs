// End-to-end checks in headless Chromium against the TEST mock backend (tests/mock-backend.mjs). Reports real pass/fail.
import { spawn } from 'node:child_process'; import fs from 'node:fs'; import path from 'node:path'; import { fileURLToPath } from 'node:url';
import { startMock } from './mock-backend.mjs';
let chromium; try { ({ chromium } = await import('playwright')); } catch { ({ chromium } = await import('/opt/npm-tools/node_modules/playwright/index.mjs')); }
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..'); const shots = path.join(root, 'tests', 'screens'); fs.mkdirSync(shots, { recursive: true });
const web = spawn('node', ['scripts/serve.mjs', '5199'], { cwd: root, stdio: 'ignore' }); await new Promise(r => setTimeout(r, 600));
const mock = await startMock(8765); const T = (k, v) => fetch('http://127.0.0.1:8765/__test/' + k + '?json=' + encodeURIComponent(JSON.stringify(v || {}))).then(r => r.json());
const results = []; const ok = (n, c, d = '') => { results.push([c ? 'PASS' : 'FAIL', n, d]); console.log((c ? 'PASS ' : 'FAIL ') + n + (d ? ' — ' + d : '')); };
const browser = await chromium.launch({ args: ['--autoplay-policy=no-user-gesture-required'] });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } }); const page = await ctx.newPage();
const consoleErrs = [], failedReq = []; page.on('console', m => { if (m.type() === 'error') consoleErrs.push(m.text()); }); page.on('pageerror', e => consoleErrs.push('PAGEERROR ' + e.message)); page.on('requestfailed', r => failedReq.push(r.url() + ' ' + (r.failure() || {}).errorText)); page.on('response', r => { if (r.status() >= 400 && !r.url().includes('/vendor/')) failedReq.push(r.status() + ' ' + r.url()); });
const base = 'http://127.0.0.1:5199/index.html'; const $ = s => page.locator(s);
const wait = ms => page.waitForTimeout(ms);
try {
  await page.addInitScript(() => { localStorage.setItem('aerosoil.apiBase', 'http://127.0.0.1:8765'); });
  // 1 landing
  await page.goto(base); await $('.landing video').waitFor(); ok('landing: loop video present, looping + muted', await page.evaluate(() => { const v = document.querySelector('.landing video'); return v.loop && v.muted; }));
  await wait(1500); const playing = await page.evaluate(() => { const v = document.querySelector('.landing video'); return !v.paused && v.currentTime > 0; }); ok('landing: video is actually playing', playing);
  await page.screenshot({ path: shots + '/01-landing.png' });
  await page.mouse.click(300, 300); await $('#u').waitFor({ timeout: 3000 }); ok('landing: click anywhere → login', page.url().endsWith('#/login'));
  // 2 login
  await wait(700); await page.screenshot({ path: shots + '/02-login.png' });
  ok('login: sign-in disabled until both fields filled', await $('button[type=submit]').isDisabled());
  await $('#u').fill('admin'); await $('#p').fill('wrong'); await $('button[type=submit]').click(); await $('.form-err:has-text("Wrong")').waitFor(); ok('login: wrong credentials show an inline error', true);
  await $('#p').fill('123456'); ok('login: password reveal toggles', await (async () => { await $('.pw button').click(); return (await $('#p').getAttribute('type')) === 'text'; })()); await $('.pw button').click();
  await $('button[type=submit]').click(); await page.waitForURL('**#/onboarding', { timeout: 4000 }); ok('login: mock credentials → onboarding (first time)', true);
  // route guard
  // 3 onboarding stage 1
  await $('text=Activate hardware').first().waitFor(); ok('onboarding: no Skip button on first run', (await $('.ob-top >> text=Skip').count()) === 0);
  await T('set', { devices: 'down' }); await $('button:has-text("Activate hardware")').click(); await $('.issue').waitFor(); ok('onboarding: device offline → contextual issue shown', (await $('.issue').innerText()).includes('No ESP32'));
  await page.screenshot({ path: shots + '/03-onboarding-issue.png' });
  await T('set', { devices: 'up' }); await $('button:has-text("Check again")').click(); await $('.okbox:has-text("Connected")').waitFor(); ok('onboarding: healthy chain → "Connected"', true);
  await $('#cat-control').waitFor({ timeout: 4000 }); ok('onboarding: auto-advances to the settings stage', true);
  // stage 2: validation, then valid save
  await $('button:has-text("Save and continue")').click(); await wait(300); ok('onboarding: empty required fields show validation errors', (await $('.row-s .err:not(:empty)').count()) >= 5);
  await page.screenshot({ path: shots + '/04-onboarding-settings.png' });
  const setv = async (k, v) => { await $(`[data-k="profile.${k}"] input, [data-k="profile.${k}"] textarea`).first().fill(String(v)); };
  await setv('name', 'Test tomato'); await setv('plant_type', 'tomato'); await setv('moisture_start_pct', 30); await setv('moisture_stop_pct', 45); for (const [k, v] of Object.entries({ sensor_freshness_s: 60, max_runtime_s: 120, min_off_s: 300, manual_assist_start_grace_s: 120, manual_assist_stop_grace_s: 60 })) await setv(k, v);
  // category bar scroll + shake
  await $('.catbar button:has-text("Pump safety")').click(); await wait(900); ok('category bar: click scrolls to the category', await page.evaluate(() => { const r = document.querySelector('#cat-pump').getBoundingClientRect(); return r.top < 400; }));
  await $('.catbar button:has-text("Pump safety")').click(); await wait(100); ok('category bar: clicking the current category shakes it', await page.evaluate(() => document.querySelector('#cat-pump').classList.contains('shake')));
  await $('button:has-text("Save and continue")').click(); await page.waitForURL('**#/dashboard', { timeout: 6000 }); ok('onboarding: valid save → dashboard', true);
  ok('backend received the profile (PUT) ', (await T('calls')).includes('PUT /api/plant/profile'));
  // 4 dashboard
  await $('.sens-grid .sens').first().waitFor(); await wait(1200);
  ok('dashboard: 7 sensor tiles with values', (await $('.sens .val').allInnerTexts()).filter(t => /\d/.test(t)).length === 7);
  ok('dashboard: 4 health dots', (await $('.hdot').count()) === 4);
  ok('dashboard: mode indicator present', (await $('.mode-pill').count()) === 1);
  ok('dashboard: pump controller shows status + SIMULATION badge', (await $('.pump').innerText()).includes('SIMULATION'));
  ok('dashboard: moisture chart renders (svg path)', (await $('svg.chart path.line').count()) === 1);
  ok('dashboard: AI section shows backend sentence', (await $('.c-ai').innerText()).includes('42 min'));
  // ── AI Assistant card: six sections ──
  const ai = $('.c-ai'); const aiTxt = async () => (await ai.innerText());
  ok('AI card: has exactly six numbered sections', (await $('.c-ai .ai-sec').count()) === 6);
  const titles = (await $('.c-ai .ai-sec h3').allInnerTexts()).map(t => t.replace(/^\d+\s*/, '').trim()); ok('AI card: section titles in the requested order', titles.join('|') === 'Model loading status|Time to start|Watering need probability|Moisture forecast|Recommendation|Data sufficiency', titles.join('|'));
  let t = await aiTxt(); ok('AI §1: both models listed as Loaded with versions', (t.match(/Loaded/g) || []).length >= 2 && t.includes('v1.0.0') && t.includes('Time-to-start model') && t.includes('Moisture forecast model'));
  ok('AI §2: median, P10 and P90 minutes shown', /≈ 42/.test(t) && t.includes('30 min') && t.includes('61 min'));
  ok('AI §3: probabilities for 15/30/60 min (18 / 71 / 96 %)', t.includes('18 %') && t.includes('71 %') && t.includes('96 %') && (await $('.c-ai .prob').count()) === 3);
  ok('AI §3: early-warning tick drawn on the 30-min row only', (await $('.c-ai .pbar u').count()) === 1);
  ok('AI §4: moisture forecast at 15/30/60 min with change vs now', (await $('.c-ai .fc').count()) === 3 && t.includes('40.2') && t.includes('36.8') && t.includes('29.1') && t.includes('vs now'));
  ok('AI §4: forecast at/below start threshold is flagged', (await $('.c-ai .fc.low').count()) === 1);
  ok('AI §5: type, reason, reason_code and reliability shown', t.includes('Watering required soon') && t.includes('reason_code: start_threshold_expected') && t.includes('Reliability: OK'));
  ok('AI §6: both models report "Sufficient"', (t.match(/Sufficient/g) || []).length === 2);
  await ai.scrollIntoViewIfNeeded(); await ai.screenshot({ path: shots + '/05b-ai-card.png' });
  const ai2 = async (mode) => { await T('set', { aiMode: mode }); await wait(16500); return aiTxt(); };   // AI poll interval is 15 s
  t = await ai2('insufficient'); ok('AI §6: not enough history → "Not enough history" for both models + explanation', (t.match(/Not enough history/g) || []).length === 2 && t.includes('15 minutes'));
  ok('AI §2/§3/§4 degrade to explanations (no fake numbers) when history is missing', t.includes('Not applicable') || t.includes('Not enough recent readings') || t.includes('The AI prediction is not available'));
  t = await ai2('pump'); ok('AI §4: no forecast while the pump runs, with the reason', t.includes('Not produced while the pump is running') && t.includes('Not applicable'));
  t = await ai2('warn'); ok('AI §6: model warnings are listed', t.includes('outside the training range'));
  t = await ai2('unloaded'); ok('AI §1: unloaded models show "Not loaded" and the backend reason', (t.match(/Not loaded/g) || []).length >= 2 && t.includes('model_artifact_missing'));
  await T('set', { aiMode: 'ok', ai: false }); await wait(16500); t = await aiTxt(); ok('AI off: sections explain "The AI is turned off" (no stale numbers)', t.includes('turned off') && !t.includes('≈ 42'));
  await T('set', { ai: true, aiMode: 'ok' }); await wait(16500);
  await page.screenshot({ path: shots + '/05-dashboard.png' });
  // manual assist icon
  ok('dashboard: assist icon hidden while Manual Assist off', (await $('.assist-ico').count()) === 0);
  await T('set', { assist: true }); await wait(5500); ok('dashboard: assist icon appears when on', (await $('.assist-ico').count()) === 1);
  // pump colour per mode
  const cls = async () => $('.pump').getAttribute('class'); ok('pump card styled for manual+assist', (await cls()).includes('m-assist'));
  await T('set', { assist: false, mode: 'AUTO' }); await wait(5500); ok('pump card styled for auto', (await cls()).includes('m-auto'));
  await T('set', { mode: 'MANUAL' }); await wait(5500);
  // pump command
  await $('.pump button:has-text("Turn on")').click(); await $('dialog.dlg button:has-text("Turn on")').click(); await $('.pump .note:has-text("PENDING")').waitFor({ timeout: 3000 }); ok('pump: command shows PENDING response block (not "on")', true);
  await page.waitForFunction(() => document.querySelector('.pump')?.innerText.includes('CONFIRMED'), null, { timeout: 12000 }); ok('pump: block becomes CONFIRMED after device confirms', true);
  // notification popup
  await T('alert'); await $('.pop[data-aid]').waitFor({ timeout: 6000 }); ok('notification: backend pump alert pops up with details', (await $('.pop[data-aid]').innerText()).includes('29.5'));
  await page.screenshot({ path: shots + '/06-notification.png' });
  await $('.pop[data-aid] button:has-text("Turn pump")').click(); await wait(800); ok('notification: action posts to /api/alerts/{id}/action', (await T('calls')).some(c => c.includes('/api/alerts/al1/action')));
  // emergency stop
  await $('.pump button:has-text("Emergency stop")').click(); await $('dialog.dlg button:has-text("Emergency stop")').click(); await page.waitForFunction(() => document.querySelector('.pump')?.className.includes('m-emergency'), null, { timeout: 8000 }); ok('pump: emergency stop turns the card red + offers Clear', true);
  await $('.pump button:has-text("Clear stop")').click(); await $('dialog.dlg button:has-text("Clear stop")').click(); await wait(300);
  // sidebar
  await $('.side .icon-btn').first().click(); ok('sidebar: toggle collapses to icons only', await page.evaluate(() => document.querySelector('.app').classList.contains('collapsed') && getComputedStyle(document.querySelector('.nav a .lbl')).display === 'none'));
  await page.screenshot({ path: shots + '/07-sidebar-collapsed.png' }); await $('.side .icon-btn').first().click(); ok('sidebar: expands with logo + names', await page.evaluate(() => getComputedStyle(document.querySelector('.side-head .logo')).display !== 'none'));
  ok('sidebar: exactly the 5 required destinations + dashboard', (await $('.nav a').allInnerTexts()).map(s => s.trim()).join('|') === 'Dashboard|Structure|Health|Log|Settings|About');
  // health dot click → health tab
  await $('.hdot').nth(2).click(); await page.waitForURL('**#/health?tab=mqtt'); ok('health dot (mqtt) → health page, MQTT tab selected', (await $('.tabs button[aria-selected=true]').innerText()).includes('MQTT'));
  // 6 health
  await wait(600); ok('health: 4 tabs', (await $('.tabs button').count()) === 4); ok('health: viewport present on every tab (3D or labelled fallback)', await (async () => { for (const t of ['AI', 'Hardware', 'MQTT', 'Database']) { await $(`.tabs button:has-text("${t}")`).click(); await wait(250); if (!(await $('.viewport').count())) return false; } return true; })());
  await $('.tabs button:has-text("Hardware")').click(); await wait(800); await page.screenshot({ path: shots + '/08-health-hardware.png' });
  const has3d = await page.evaluate(() => !!document.querySelector('.viewport canvas')); ok('health: 3D canvas rendered (needs vendor/three.module.js)', has3d, has3d ? '' : 'Three.js not vendored in this environment → fallback shown');
  // 5 structure
  await page.goto(base + '#/structure'); await $('.canvas .node').first().waitFor(); ok('structure: starts with exactly 3 parts', (await $('.canvas .node').count()) === 3);
  await page.screenshot({ path: shots + '/09-structure-top.png' }); await $('.canvas .node').first().click(); await wait(400); ok('structure: clicking a part shows its interior (8 hardware nodes)', (await $('.canvas .node').count()) === 8);
  await $('.canvas .node').nth(4).click(); await wait(300); ok('structure: selecting a node opens its detail panel', (await $('.side-panel').count()) === 1); await page.screenshot({ path: shots + '/10-structure-hardware.png' });
  await $('button:has-text("All parts")').click(); await wait(300); ok('structure: back returns to the 3 parts', (await $('.canvas .node').count()) === 3);
  // 7 log
  await page.goto(base + '#/log'); await $('table.tbl tbody tr').first().waitFor(); const n1 = await $('table.tbl tbody tr').count(); ok('log: loads entries', n1 > 0, n1 + ' rows');
  await $('.toolbar select').first().selectOption('error'); await wait(700); const sev = await $('table.tbl .lvl').allInnerTexts(); ok('log: level filter (error and above) only shows error/critical', sev.length > 0 && sev.every(s => ['error', 'critical'].includes(s.toLowerCase())), sev.length + ' rows');
  await $('.toolbar select').first().selectOption(''); await wait(600); await $('button:has-text("Load older entries")').click(); await wait(600); ok('log: pagination loads older entries', (await $('table.tbl tbody tr').count()) > n1);
  await $('input[type=search]').fill('test event 7'); await wait(200); ok('log: search filters loaded rows', (await $('table.tbl tbody tr').count()) < 50);
  await page.screenshot({ path: shots + '/11-log.png' });
  // 8 settings
  await page.goto(base + '#/settings'); await $('#cat-control').waitFor(); await wait(500);
  ok('settings: no JSON/raw config shown', !(await $('.settings').innerText()).match(/[{}]\s*"|yaml/i));
  const sw = $('[data-k="control.assist"] .switch'); const before = await sw.getAttribute('aria-checked'); await sw.click(); ok('settings: toggle marks the row unsaved + bar says Unsaved changes', (await $('.savebar').innerText()).includes('Unsaved') && (await $('.row-s.dirty').count()) === 1);
  await $('button:has-text("Save changes")').click(); await wait(800); ok('settings: save persists + shows "All changes saved"', (await $('.savebar').innerText()).includes('All changes saved') && (await mock.S.assist) === (before !== 'true'));
  await $('[data-k="profile.moisture_stop_pct"] input[type=number]').fill('20'); await $('button:has-text("Save changes")').click(); await wait(400); ok('settings: invalid (stop < start) blocked with a message next to the field', (await $('[data-k="profile.moisture_stop_pct"] .err').innerText()).includes('higher'));
  await $('button:has-text("Reset")').click(); await wait(200); ok('settings: Reset reverts unsaved edits', (await $('[data-k="profile.moisture_stop_pct"] input[type=number]').inputValue()) === '45');
  await $('#btn-test').click(); await page.waitForFunction(() => document.querySelector('#test-res')?.textContent.includes('Connected'), null, { timeout: 5000 }); ok('settings: Test connection reports the real health result', true);
  await $('button:has-text("Restore defaults")').click(); ok('settings: Restore defaults asks for confirmation', (await $('dialog.dlg').count()) === 1); await $('dialog.dlg button:has-text("Cancel")').click();
  await page.screenshot({ path: shots + '/12-settings.png', fullPage: false });
  // 9 about
  await page.goto(base + '#/about'); await $('.about-sec').first().waitFor(); ok('about: 5 sections', (await $('.about-sec').count()) === 5); await $('.about-prog button:has-text("Next")').click(); await wait(1200); ok('about: Next scrolls to section 2', (await $('#ap-l').innerText()).startsWith('2')); await page.screenshot({ path: shots + '/13-about.png' });
  // unreachable backend
  await page.goto(base + '#/dashboard'); await wait(1500); await T('set', { reachable: false }); await $('.card.alert-bad:has-text("unreachable")').waitFor({ timeout: 9000 }); ok('dashboard: backend down → clear "unreachable" banner, dots not green', (await $('.hdot .dot.ok').count()) === 0); await page.screenshot({ path: shots + '/14-unreachable.png' }); await T('set', { reachable: true });
  // returning user skip
  await page.evaluate(() => localStorage.setItem('aerosoil.onboarded', '1')); await page.goto(base + '#/onboarding'); await wait(600); ok('onboarding: Skip appears for a returning user', (await $('.ob-top >> text=Skip').count()) === 1);
  // route guard
  await page.evaluate(() => sessionStorage.clear()); await page.goto(base + '#/dashboard'); await wait(500); await page.reload(); await wait(600); ok('route guard: inner page without session → login', page.url().endsWith('#/login'));
  // mobile
  const mctx = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }); const m = await mctx.newPage(); await m.addInitScript(() => { localStorage.setItem('aerosoil.apiBase', 'http://127.0.0.1:8765'); sessionStorage.setItem('aerosoil.session', '1'); localStorage.setItem('aerosoil.onboarded', '1'); });
  await m.goto(base + '#/dashboard'); await m.locator('.sens').first().waitFor(); await m.waitForTimeout(800);
  const ovf = await m.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth); ok('mobile 390px: dashboard has no horizontal overflow', ovf <= 1, 'overflow ' + ovf + 'px');
  ok('mobile: sidebar is an off-canvas drawer', await m.evaluate(() => document.querySelector('.side').getBoundingClientRect().right <= 1)); await m.locator('.menu-btn').click(); await m.waitForTimeout(400); ok('mobile: menu button opens the drawer', await m.evaluate(() => document.querySelector('.side').getBoundingClientRect().left >= -1)); await m.screenshot({ path: shots + '/15-mobile-drawer.png' });
  await m.locator('.scrim').click({ position: { x: 370, y: 400 } }); await m.waitForTimeout(300); await m.screenshot({ path: shots + '/16-mobile-dashboard.png' });
  for (const r of ['settings', 'log', 'health', 'structure', 'about']) { await m.goto(base + '#/' + r); await m.waitForTimeout(900); const o = await m.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth); ok('mobile 390px: #/' + r + ' no horizontal overflow', o <= 1, 'overflow ' + o + 'px'); }
  await m.screenshot({ path: shots + '/17-mobile-about.png' });
  const tctx = await browser.newContext({ viewport: { width: 820, height: 1180 } }); const tp = await tctx.newPage(); await tp.addInitScript(() => { localStorage.setItem('aerosoil.apiBase', 'http://127.0.0.1:8765'); sessionStorage.setItem('aerosoil.session', '1'); }); await tp.goto(base + '#/dashboard'); await tp.waitForTimeout(1500); await tp.screenshot({ path: shots + '/18-tablet-dashboard.png' }); ok('tablet 820px: dashboard no horizontal overflow', (await tp.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)) <= 1);
} catch (e) { ok('TEST RUN ABORTED', false, String(e.message).split('\n')[0]); try { await page.screenshot({ path: shots + '/zz-abort.png' }); } catch {} }
const uniq = a => [...new Set(a)];
console.log('\nConsole errors:', uniq(consoleErrs).length ? '\n  ' + uniq(consoleErrs).join('\n  ') : 'none'); console.log('Failed/4xx-5xx requests:', uniq(failedReq).length ? '\n  ' + uniq(failedReq).join('\n  ') : 'none');
const f = results.filter(r => r[0] === 'FAIL').length; console.log(`\n${results.length - f}/${results.length} passed, ${f} failed`);
await browser.close(); await mock.close(); web.kill(); process.exit(f ? 1 : 0);
