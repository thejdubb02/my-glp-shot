#!/usr/bin/env node
// Home and shot dialog self-test: countdownText and suggestSite in js/shots.js.
//
// Under one hour left the home card used to read "0h". The suggested next
// site used the old two-sided abdomen names, which the site picker no longer
// offers, so it was never preselected and ignored the four abdomen quadrants.
//
//   run via: bash scripts/run-tests.sh
import { loadApp, Assert } from './lib/app-harness.mjs';

const A = new Assert('countdown');
const { R } = await loadApp({ domMode: 'stub' });

const H = 3600000, D = 24 * H, M = 60000;
const t = ms => R(`countdownText(${ms})`);
A.eq('days and hours', t(2 * D + 5 * H + 10 * M), '2d 5h');
A.eq('hours and minutes', t(5 * H + 10 * M), '5h 10m');
A.eq('hours and minutes under a day', t(1 * H + 30 * M), '1h 30m');
A.eq('minutes under an hour', t(42 * M + 5000), '42m');
A.eq('under a minute', t(20000), '1m');

// ---------- suggested site is always one the picker offers ----------
const sug = shots => R(`suggestSite(${JSON.stringify(shots)})`);
const at = (site, day) => ({ site, when: new Date(Date.UTC(2027, 0, day)).toISOString() });
A.eq('no shots: a canonical site', R('CANONICAL_SITES').includes(sug([])), true);
const allButOne = R('CANONICAL_SITES').filter(s => s !== 'Thigh — Right').map((s, i) => at(s, 20 - i));
A.eq('picks the one site never used', sug(allButOne), 'Thigh — Right');
const everyUsed = R('CANONICAL_SITES').map((s, i) => at(s, 20 - i));
A.eq('picks the least recent', sug(everyUsed), R('CANONICAL_SITES').at(-1));
// A legacy "Abdomen — Left" shot counts as the lower left quadrant.
const legacy = everyUsed.map(s => s.site === 'Upper arm — Right' ? at('Abdomen — Left', 1) : s)
  .filter(s => s.site !== 'Abdomen — Lower Left');
A.eq('legacy name counts as lower left', sug(legacy), 'Upper arm — Right');
A.eq('site shown with a hyphen', R(`siteLabel('Abdomen — Upper Left')`), 'Abdomen - Upper Left');

A.report();
