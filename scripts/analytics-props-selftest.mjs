// Analytics events must never carry anything derived from health records.
// Scans every shipped web/app/js file for track(...) calls and fails when one
// passes a prop that is a reading (value, dose, mood, score), a record count
// (shots, weights, stores, merged), timing (backdate_days) or a size of what
// was written (length), or a badge id (lost50 is a weight loss). Event names and coarse flags (has_site, unit) are fine.
//
//   node scripts/analytics-props-selftest.mjs
import { readdirSync, readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const dir = join(dirname(fileURLToPath(import.meta.url)), '..', 'web', 'app', 'js');
const banned = /[{,]\s*(value|dose|weights?|mood|appetite|score|level|shots|stores|merged|backdate_days|length|id)\s*[:,}]/;
const fails = [];
for (const f of readdirSync(dir).filter(n => n.endsWith('.js'))) {
  const src = readFileSync(join(dir, f), 'utf8');
  // Each track( call up to its closing ");" (props objects span lines).
  // A props value computed with .length is a count of records or text.
  for (const m of src.matchAll(/\btrack\(\s*[^;]*?\);/gs)) {
    if (banned.test(m[0]) || /\.length\b/.test(m[0])) {
      const line = src.slice(0, m.index).split('\n').length;
      fails.push(`${f}:${line}: ${m[0].replace(/\s+/g, ' ').slice(0, 100)}`);
    }
  }
}
for (const x of fails) console.log('FAIL ' + x);
console.log(fails.length ? `\n${fails.length} track call(s) send a health value` : 'ok   no track call sends a health value');
process.exit(fails.length ? 1 : 0);
