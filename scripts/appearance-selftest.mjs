#!/usr/bin/env node
// Appearance self-test: the color palette and emoji style pickers live in
// Settings (Appearance), not on the Premium tab, and their Premium pills show
// as unlocked for a paying user like the other Premium cards.
//
//   run via: bash scripts/run-tests.sh
import fs from 'node:fs';
import { loadApp, Assert } from './lib/app-harness.mjs';

const A = new Assert('appearance');
const html = fs.readFileSync(new URL('../web/app/index.html', import.meta.url), 'utf8');
const settingsStart = html.indexOf('<main id="view-settings"');
const settingsEnd = html.indexOf('</main>', settingsStart);
for (const id of ['set-theme', 'theme-grid', 'emoji-style-grid', 'appetite-style-grid']) {
  const at = html.indexOf(`id="${id}"`);
  A.eq(`${id} is in Settings`, at > settingsStart && at < settingsEnd, true);
}
A.eq('no picker card left on the Premium tab', /data-tab="more"[^>]*>\s*<div class="card-head">\s*<h2>(App theme|Mood emoji|Appetite emoji)/.test(html), false);

const { R } = await loadApp({ domMode: 'sticky' });
const unlocked = {};
for (const sel of ['#theme-lock', '#emoji-lock', '#appetite-emoji-lock']) {
  R(`document.querySelector(${JSON.stringify(sel)})`).classList.toggle = (c, on) => { if (c === 'unlocked') unlocked[sel] = on; };
}
// A free user gets the upgrade prompt on tap; after upgrading, the same pill
// (wired while free) must not prompt again.
let clickFn = null, upgrades = 0;
R('document.querySelector("#theme-lock")').addEventListener = (ev, fn) => { if (ev === 'click') clickFn = fn; };
R('openUpgradeDialog = () => { globalThis.__upgrades = (globalThis.__upgrades || 0) + 1; }; isPremium = () => false; applyPremiumGates();');
clickFn && clickFn();
upgrades = R('globalThis.__upgrades || 0');
A.eq('free user tap opens upgrade', upgrades, 1);
R('isPremium = () => true; applyPremiumGates();');
clickFn && clickFn();
A.eq('premium user tap does not open upgrade', R('globalThis.__upgrades || 0'), 1);
for (const sel of ['#theme-lock', '#emoji-lock', '#appetite-emoji-lock']) A.eq(`${sel} unlocked for Premium`, unlocked[sel], true);
A.report();
