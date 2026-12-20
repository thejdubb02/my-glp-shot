// Analytics events must never carry anything derived from health records:
// not a reading, a count, a date, a size, a category or even which fields an
// entry has. Scans every shipped web/app/js file for track(...) calls and
// fails when one passes a prop outside an allowlist of app settings and UI
// state, or computes a prop with .length.
//
//   node scripts/analytics-props-selftest.mjs
import { readdirSync, readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const dir = join(dirname(fileURLToPath(import.meta.url)), '..', 'web', 'app', 'js');
// Each key here must describe the app, never the user's records. Adding one
// needs the same care as a privacy page change.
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
if (calls < 20) fails.push(`only ${calls} track() calls found: scanner broken?`);
for (const x of fails) console.log('FAIL ' + x);
console.log(fails.length ? `\n${fails.length} problem(s)` : `ok   ${calls} track calls, every prop on the allowlist`);
process.exit(fails.length ? 1 : 0);
