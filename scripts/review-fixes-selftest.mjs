#!/usr/bin/env node
// Regression tests for the bugs found in the December 2026 code review.
// Each block fails without its fix.
//
//   FAKE_INDEXEDDB_PATH=/abs/path/to/node_modules/fake-indexeddb \
//     node scripts/review-fixes-selftest.mjs
import fs from 'node:fs';
import vm from 'node:vm';
import { loadApp, Assert, readAppSource } from './lib/app-harness.mjs';

// A zone west of UTC, so a date-only string parsed as UTC shows up.
process.env.TZ = 'America/New_York';

const A = new Assert('review fixes');
const read = (p) => fs.readFileSync(new URL(`../web/${p}`, import.meta.url), 'utf8');
const { R, sandbox, nodeFor } = await loadApp({ domMode: 'sticky' });
const set = (patch) => { sandbox.__patch = patch; R('Object.assign(settings, __patch)'); };
const clear = async (...stores) => { for (const s of stores) await R(`withStore('${s}','readwrite',(o)=>o.clear())`); };
const t = async (name, fn) => { try { await fn(); } catch (e) { A.check(name, false, e.message); } };
const daysAgo = (n) => new Date(Date.now() - n * 86400000).toISOString();
await R('openDB()');

// ---------- a restore keeps the settings whose default is null ----------
await t('a restore keeps the settings whose default is null', async () => {
  const out = R(`sanitizeSettings({ startWeight: 200, goalWeight: 150, timezone: 'Europe/Berlin', lastBackup: '2026-05-01T10:00:00.000Z' })`);
  A.eq('start weight survives a restore', out.startWeight, 200);
  A.eq('goal weight survives a restore', out.goalWeight, 150);
  A.eq('timezone survives a restore', out.timezone, 'Europe/Berlin');
  A.eq('last backup date survives a restore', out.lastBackup, '2026-05-01T10:00:00.000Z');
  const bad = R(`sanitizeSettings({ startWeight: -5, goalWeight: '<b>', timezone: 'Not/AZone', lastBackup: 'yesterday' })`);
  A.eq('junk values are dropped', Object.keys(bad).length, 0);
});

// ---------- two merges at once do not duplicate rows ----------
await t('two merges at once do not duplicate rows', async () => {
  await clear('shots');
  sandbox.__p = { shots: [{ uid: 'same-shot', when: daysAgo(3), dose: 5 }] };
  await Promise.all([R('applyPulledPayload(__p)'), R('applyPulledPayload(__p)')]);
  A.eq('concurrent merges add one row', (await R(`dbAll('shots')`)).length, 1);
});

// ---------- a read during a write cannot leave a stale daily cache ----------
await t('a read during a write cannot leave a stale daily cache', async () => {
  await clear('moods');
  await R(`saveMood('2026-04-01', 3)`);
  // The read starts first, so its transaction sees the old rows and caches them.
  const during = R(`readDailySorted('moods')`);
  const write = R(`saveMood('2026-04-02', 4)`);
  await write; await during;
  A.eq('mood saved during a read shows afterwards', (await R(`readDailySorted('moods')`)).length, 2);
});

// ---------- merges also wait for other tabs ----------
await t('merges also wait for other tabs', async () => {
  await clear('shots');
  const rows = async () => (await R(`dbAll('shots')`)).length;
  let lock = null, release;
  // Another tab holds the lock until release() is called.
  const held = new Promise((r) => { release = r; });
  sandbox.navigator.locks = { request: async (name, fn) => { lock = name; await held; return fn(); } };
  sandbox.__p = { shots: [{ uid: 'locked-shot', when: daysAgo(2), dose: 5 }] };
  const merge = R('applyPulledPayload(__p)');
  await new Promise((r) => setTimeout(r, 100));
  const whileHeld = await rows();
  release();
  await merge;
  delete sandbox.navigator.locks;
  A.eq('merge holds a cross-tab lock', lock, 'mgs-apply-payload');
  A.eq('nothing is written while another tab holds the lock', whileHeld, 0);
  A.eq('the merge runs once the lock is free', await rows(), 1);
});

// ---------- shot time is read in the chosen timezone ----------
await t('shot time is read in the chosen timezone', async () => {
  set({ timezone: 'Asia/Tokyo' });
  A.eq('form time is Tokyo wall time', R(`zonedInputToDate('2026-05-01T09:00').toISOString()`), '2026-05-01T00:00:00.000Z');
  A.check('empty form time is rejected', isNaN(R(`zonedInputToDate('')`).getTime()));
  A.check('shot form uses it', !/new Date\(whenStr\)/.test(readAppSource()));
  set({ timezone: null });
});

// ---------- trend bars use the local day, not the UTC day ----------
for (const tz of ['Pacific/Kiritimati', 'Pacific/Pago_Pago']) {
  set({ timezone: tz });
  const today = R('todayISODate()');
  for (const [fn, wrap] of [['renderAppetiteTrend', '#appetite-trend-bars'], ['renderFoodNoiseTrend', '#foodnoise-trend-bars']]) {
    await R(`${fn}([{ date: '${today}', value: 2 }])`);
    A.check(`${fn} shows today in ${tz}`, new RegExp(`mood-bar good[^>]*data-date="${today}"`).test(nodeFor(wrap).innerHTML));
  }
  set({ timezone: null });
}

// ---------- supplies: expiry day and floating point dose counts ----------
await t('supplies: expiry day and floating point dose counts', async () => {
  await clear('supplies');
  set({ defaultDose: 2.4 });
  const today = R('todayISODate()');
  await R(`saveSupply({ type: 'pen', total_mg: 9.6, expires_at: '${today}', opened_at: '2026-01-01' })`);
  sandbox.__shots = [{ when: daysAgo(1), dose: 2.4 }];
  await R('renderSupplies(__shots)');
  const html = nodeFor('#supply-list').innerHTML;
  A.check('a pen expiring today is not "expired"', /Expires in 0d/.test(html), html);
  A.check('three doses left, not two', /~3 doses left/.test(html), html);
  set({ defaultDose: 0.1 });
  nodeFor('#supply-total-mg').value = '0.3';
  R('updateSupplyReadout()');
  A.check('supply readout counts 3 doses', /about 3 doses/.test(nodeFor('#supply-readout').textContent));
});

// ---------- reminder queue never drops shot reminders ----------
await t('reminder queue never drops shot reminders', async () => {
  await clear('shots');
  await R(`dbAdd('shots', { when: '${daysAgo(1)}', dose: 5 })`);
  const daily = Object.fromEntries(R('DAILY_REMINDERS').map(r => [r.key, { enabled: true, time: '09:00' }]));
  set({ notify: true, cadenceDays: 7, dailyReminders: daily });
  const out = await R('computeUpcomingReminders()');
  A.eq('queue is capped', out.length, R('PUSH_MAX_QUEUED'));
  A.eq('every shot reminder in the window is queued', out.filter(r => r.kind === 'shot').length, 4);
  A.check('queue is in time order', out.every((r, i) => !i || out[i - 1].fireAt <= r.fireAt));
  set({ notify: false, dailyReminders: {} });
});

// ---------- info cards ----------
await t('info cards', async () => {
  await clear('shots', 'weights');
  await R(`dbAdd('shots', { when: '${daysAgo(71)}', dose: 2.5 })`);
  await R(`dbAdd('shots', { when: '${daysAgo(1)}', dose: 2.5 })`);
  A.check('progress card counts weeks from the first shot', /10 weeks since first shot/.test(await R(`INFO_TOPICS['progress-stats'].body()`)));
  for (const n of [1, 2]) await R(`dbPut('weights', { date: '${daysAgo(n).slice(0, 10)}', value: 200, unit: 'lb' })`);
  A.check('plateau card does not flag two entries', /need at least 4/.test(await R(`INFO_TOPICS['plateau'].body()`)));
});

// ---------- severe side effects still surface after a dose increase ----------
await t('severe side effects still surface after a dose increase', async () => {
  await clear('shots', 'symptoms');
  set({ cadenceDays: 7 });
  await R(`dbAdd('shots', { when: '${daysAgo(12)}', dose: 2.5, sideEffects: { nausea: 'severe' } })`);
  await R(`dbAdd('shots', { when: '${daysAgo(5)}', dose: 5, sideEffects: { nausea: 'severe' } })`);
  await R('evaluateGuidanceTriggers()');
  const hint = nodeFor('#guidance-hint');
  A.check('side effect hint shows', /side_effects_high/.test(hint.innerHTML), hint.innerHTML);
});

// ---------- cancelling the medication change prompt logs nothing ----------
await t('cancelling the medication change prompt logs nothing', async () => {
  await clear('medChanges');
  let click;
  nodeFor('#medchange-log-btn').addEventListener = (_e, fn) => { click = fn; };
  R('setupMedChangeUI()');
  await click();
  A.eq('cancel writes no entry', (await R(`dbAll('medChanges')`)).length, 0);
});

// ---------- the install button is wired once ----------
await t('the install button is wired once', async () => {
  let wired = 0;
  for (const id of ['#show-install-prompt', '#install-dismiss']) nodeFor(id).addEventListener = () => { wired++; };
  R('setupInstallBanner()');
  A.eq('setupInstallBanner leaves those two to wireCriticalUI', wired, 0);
});

// ---------- import: cancel clears the picker, a restore is synced ----------
await t('import: cancel clears the picker, a restore is synced', async () => {
  const file = { name: 'b.json', text: async () => JSON.stringify({ version: 8, shots: [] }) };
  const ev = { target: { files: [file], value: 'b.json' } };
  sandbox.__ev = ev;
  sandbox.confirm = () => false;
  await R('importData(__ev)');
  A.eq('cancelled import can be picked again', ev.target.value, '');
  sandbox.confirm = () => true;
  R('var __dirty = 0; markSyncDirty = async () => { __dirty++; }');
  ev.target.value = 'b.json';
  await R('importData(__ev)');
  A.eq('restore queues a sync', R('__dirty'), 1);
});

// ---------- the PDF report prints without an inline script (CSP) ----------
await t('the PDF report prints without an inline script (CSP)', async () => {
  let html = '', printed = false;
  sandbox.open = () => ({ document: { write: (h) => { html += h; }, close() {} }, focus() {}, print() { printed = true; } });
  await R(`runPdfExport({ range: 'all', sections: ['shots'] })`);
  A.check('report has no inline script', html.length > 0 && !/<script/i.test(html));
  A.check('print dialog is opened', printed);
});

// ---------- the doctor view shows the range that was shared ----------
await t('the doctor view shows the range that was shared', async () => {
  const root = { innerHTML: '', textContent: '', appendChild() {} };
  const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, true, ['encrypt', 'decrypt']);
  const hex = Buffer.from(await crypto.subtle.exportKey('raw', key)).toString('hex');
  const open = async (data) => {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, new TextEncoder().encode(JSON.stringify(data)));
    const json = { iv: Buffer.from(iv).toString('base64'), ciphertext: Buffer.from(ct).toString('base64'), expiresAt: 2e9 };
    root.innerHTML = '';
    await vm.runInNewContext(read('app/view.js').replace(/^\(async function\(\)\{/m, 'globalThis.done = (async function(){'), {
      document: { getElementById: () => root }, location: { hash: `#t=abc&k=${hex}` }, IS_NATIVE: false, apiUrl: (p) => p,
      fetch: async () => ({ ok: true, status: 200, json: async () => json }),
      URLSearchParams, Uint8Array, TextDecoder, atob, crypto, Date, Math, JSON, Number, String, Array, Response, Blob, DecompressionStream,
    });
    return root.innerHTML;
  };
  const shots = [{ when: daysAgo(200), dose: 5, site: 'Old-site' }];
  const all = await open({ range: 'all', shots, weights: [] });
  A.check('an all-time share keeps old shots', /Old-site/.test(all), all.slice(0, 300));
  A.check('and is labelled all time', /All time · 1 shots/.test(all) && !/90/.test(all.split('<h2>')[0]));
  A.check('a ranged share is labelled with its range', /Last 30 days/.test(await open({ range: '30', shots: [], weights: [] })));
});

// ---------- static assets ----------
await t('static assets', async () => {
  for (const f of ['landing/privacy.html', 'landing/security.html', 'landing/llms-full.txt']) {
    A.check(`${f} has no dash or ellipsis characters`, !/[\u2013\u2014\u2026]/.test(read(f)));
  }
  A.check('privacy description drops the removed AI parser', !/<meta[^>]*AI parser/i.test(read('landing/privacy.html')));
  const loading = read('app/index.html').split('\n').filter(l => !l.includes('<option')).join('\n');
  A.check('app page has no ellipsis characters', !loading.includes('\u2026'));
});

// ---------- a restored setting survives a version conflict ----------
await t('a restored setting survives a version conflict', async () => {
  await R(`(async () => {
    const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
    var cloud = null, version = 0, others = 0;
    var bumpVersion = () => { version = 'other-device-' + (++others); };
    globalThis.__bump = bumpVersion;
    globalThis.__calls = 0;
    accountFetch = async (path, opts = {}) => {
      globalThis.__calls++;
      if (opts.method === 'PUT') {
        const body = JSON.parse(opts.body);
        if (cloud && body.baseUpdatedAt !== version) return { ok: false, status: 409 };
        cloud = body; version = Number.isInteger(version) ? version + 1 : 1;
        return { ok: true, status: 200, json: async () => ({ updatedAt: version }) };
      }
      return { ok: true, status: 200, json: async () => ({ exists: true, iv: cloud.iv, ciphertext: cloud.ciphertext, updatedAt: version }) };
    };
    account = { user: { id: 1 }, encryptionKey: key };
    settings.goalWeight = 180; settings.syncLastUpdatedAt = null;
    await accountSyncPush();
  })()`);
  R('__bump(); __calls = 0');
  sandbox.__ev = { target: { files: [{ name: 'b.json', text: async () => JSON.stringify({ version: 12, shots: [], settings: { goalWeight: 150 } }) }], value: 'b.json' } };
  sandbox.confirm = () => false;
  await R('importData(__ev)');
  A.eq('a cancelled restore does not sync', R('__calls'), 0);
  // Another device pushes while the confirm box is open.
  sandbox.confirm = () => { R('__bump()'); return true; };
  await R('importData(__ev)');
  await R('accountSyncPush()');
  A.eq('restored goal weight is kept', R('settings.goalWeight'), 150);
  R('account = { user: null, encryptionKey: null }');
});

// ---------- account deletion says what happens to local data ----------
await t('account deletion says what happens to local data', async () => {
  A.check('warns that another account erases it', /Account deleted\.[^']*including a new one with the same email, erases it/.test(readAppSource()));
});

// ---------- trend bars keep every day across a clock change ----------
await t('trend bars keep every day across a clock change', async () => {
  const deviceTz = process.env.TZ;
  process.env.TZ = 'UTC';
  set({ timezone: 'America/New_York' });
  R(`var __RealDate = Date; Date = class extends __RealDate {
    constructor(...a) { super(...(a.length ? a : ['2026-03-09T04:30:00Z'])); }
    static now() { return __RealDate.parse('2026-03-09T04:30:00Z'); }
  }`);
  try {
    for (const [fn, wrap] of [['renderAppetiteTrend', '#appetite-trend-bars'], ['renderFoodNoiseTrend', '#foodnoise-trend-bars'], ['renderMoodTrend', '#mood-trend-bars']]) {
      await R(`${fn}([{ date: '2026-03-08', value: 2 }])`);
      A.check(`${fn} shows the clock change day`, /data-date="2026-03-08"/.test(nodeFor(wrap).innerHTML));
    }
  } finally {
    R('Date = __RealDate');
    process.env.TZ = deviceTz;
    set({ timezone: null });
  }
});

A.report();
process.exit(0);
