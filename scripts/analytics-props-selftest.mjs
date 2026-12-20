// Analytics events must never carry anything derived from health records:
// not a reading, a count, a date, a size, a category or even which fields an
// entry has. Two checks:
// 1. The real track() from common.js drops every prop that is not on its
//    allowlist or is not a short token or small whole number. This is the
//    guard: it holds for props built in variables, spreads and computed keys.
// 2. A scan of every shipped web/app/js file flags track(...) calls whose
//    props name a key outside the allowlist, so a dropped prop is noticed.
//
//   node scripts/analytics-props-selftest.mjs
import { readdirSync, readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const dir = join(dirname(fileURLToPath(import.meta.url)), '..', 'web', 'app', 'js');
// Must match TRACK_PROPS in common.js (checked below).
const ALLOWED = new Set([
  'theme', 'style',          // theme pickers
  'tab', 'section', 'topic', // which screen or help page was opened
  'range',                   // chart range button (7, 30, 90 days)
  'unit',                    // lb or kg setting
  'plan',                    // monthly or yearly checkout button
  'via',                     // how a note save was triggered (auto, button)
  'status',                  // HTTP status of a failed request
  'platform',                // ios, android or desktop install prompt
]);
const fails = [];
let calls = 0;
for (const f of readdirSync(dir).filter(n => n.endsWith('.js'))) {
  const src = readFileSync(join(dir, f), 'utf8');
  // Each track( call up to its closing ");" (props objects span lines).
  for (const m of src.matchAll(/\btrack\(\s*[^;]*?\);/gs)) {
    if (/function\s+track\(/.test(src.slice(Math.max(0, m.index - 9), m.index + 6))) continue;
    calls++;
    const brace = m[0].indexOf('{');
    const props = brace < 0 ? '' : m[0].slice(brace);
    const keys = [...props.matchAll(/[{,]\s*([A-Za-z_$][\w$]*)\s*(?=[:,}])/g)].map(k => k[1]);
    const bad = keys.filter(k => !ALLOWED.has(k));
    if (bad.length || /\.length\b/.test(props)) {
      const line = src.slice(0, m.index).split('\n').length;
      fails.push(`${f}:${line}: ${bad.join(', ') || '.length'} in ${m[0].replace(/\s+/g, ' ').slice(0, 90)}`);
    }
  }
}
// 1. Run the shipped track() against a stub Umami.
const common = readFileSync(join(dir, 'common.js'), 'utf8');
const start = common.indexOf('const TRACK_PROPS');
const end = common.indexOf('\n}\n', common.indexOf('function track(')) + 3;
const sent = [];
const ctx = { window: { umami: { track: (e, p) => sent.push([e, p]) } } };
vm.runInNewContext(common.slice(start, end) + '\nthis.track = track;', ctx);
const cases = [
  [['shot_logged', { value: 140, theme: 'dark' }], ['shot_logged', { theme: 'dark' }]],
  [['mood_logged', { ...{ mood: 4 }, ['val' + 'ue']: 9 }], ['mood_logged', undefined]],
  [['theme_changed', { theme: 'Weight 182 lb on 2026-12-01' }], ['theme_changed', undefined]],
  [['theme_changed', { theme: { nested: 'x' } }], ['theme_changed', undefined]],
  [['weight_range_changed', { range: '30', status: 1.5 }], ['weight_range_changed', { range: '30' }]],
  [['weight_logged', { unit: 182, range: 182 }], ['weight_logged', undefined]],
  [['weight_logged', { unit: 'kg' }], ['weight_logged', { unit: 'kg' }]],
  [['smart_import_failed', { status: 42 }], ['smart_import_failed', undefined]],
  [['smart_import_failed', { status: 502 }], ['smart_import_failed', { status: 502 }]],
  [['nav_tab_click', { tab: 'log' }], ['nav_tab_click', { tab: 'log' }]],
  [['Weight 182', {}], null],
];
for (const [[e, p], want] of cases) {
  sent.length = 0;
  ctx.track(e, p);
  const got = sent[0] ? [sent[0][0], sent[0][1] === undefined ? undefined : { ...sent[0][1] }] : null;
  if (JSON.stringify(got) !== JSON.stringify(want)) fails.push(`track(${JSON.stringify([e, p])}) sent ${JSON.stringify(got)}, want ${JSON.stringify(want)}`);
}

if (calls < 20) fails.push(`only ${calls} track() calls found: scanner broken?`);
const shipped = (common.match(/const TRACK_PROPS = new Set\(\[([^\]]*)\]/) || [])[1] || '';
if ([...shipped.matchAll(/'([^']+)'/g)].map(m => m[1]).sort().join() !== [...ALLOWED].sort().join()) {
  fails.push('ALLOWED here differs from TRACK_PROPS in common.js');
}
for (const x of fails) console.log('FAIL ' + x);
console.log(fails.length ? `\n${fails.length} problem(s)` : `ok   ${calls} track calls, every prop on the allowlist`);
process.exit(fails.length ? 1 : 0);
