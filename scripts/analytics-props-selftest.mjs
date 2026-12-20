// Analytics events must never carry a logged health value. Scans every
// shipped web/app/js file for track(...) calls and fails when one passes a
// prop named like a reading (value, dose, weight, mood, appetite, score, level).
// Event names and coarse flags (has_site, unit, counts) are fine.
//
//   node scripts/analytics-props-selftest.mjs
import { readdirSync, readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const dir = join(dirname(fileURLToPath(import.meta.url)), '..', 'web', 'app', 'js');
const banned = /[{,]\s*(value|dose|weight|mood|appetite|score|level)\s*[:,}]/;
const fails = [];
for (const f of readdirSync(dir).filter(n => n.endsWith('.js'))) {
  const src = readFileSync(join(dir, f), 'utf8');
  // Each track( call up to its closing ");" (props objects span lines).
  for (const m of src.matchAll(/\btrack\(\s*[^;]*?\);/gs)) {
    if (banned.test(m[0])) {
      const line = src.slice(0, m.index).split('\n').length;
      fails.push(`${f}:${line}: ${m[0].replace(/\s+/g, ' ').slice(0, 100)}`);
    }
  }
}
for (const x of fails) console.log('FAIL ' + x);
console.log(fails.length ? `\n${fails.length} track call(s) send a health value` : 'ok   no track call sends a health value');
process.exit(fails.length ? 1 : 0);
