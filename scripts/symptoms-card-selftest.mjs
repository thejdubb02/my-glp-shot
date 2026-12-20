#!/usr/bin/env node
// Home "Any side effects today?" card self-test.
//
// The card's hint says side effects logged with a shot show up there too. This
// runs the real renderSymptomsCard against a real (fake) IndexedDB and checks
// that a shot logged today with side effects appears in the summary, and that
// the button still follows the daily entry alone.
//
//   node scripts/symptoms-card-selftest.mjs

import { loadApp, Assert } from './lib/app-harness.mjs';

const t = new Assert('Symptoms card');
const { R, nodeFor } = await loadApp({ domMode: 'sticky' });

const summary = nodeFor('#symptoms-today');
const btn = nodeFor('#symptoms-log-btn');
const today = R('todayISODate()');

await R('renderSymptomsCard()');
t.eq('empty day says nothing logged', summary.textContent, 'Nothing logged today.');
t.eq('empty day offers to log', btn.textContent, 'Log symptoms');

// A shot today at local noon, with nausea.
const when = new Date(today + 'T12:00:00').toISOString();
await R(`dbPut(STORES.shots, { id: 'shot-1', when: ${JSON.stringify(when)}, dose: 2.5, sideEffects: { nausea: 'moderate' } })`);
await R('renderSymptomsCard()');
t.check('shot side effect shows on the card', /Nausea \(moderate\)/.test(summary.textContent), summary.textContent);
t.eq('button still offers a new daily entry', btn.textContent, 'Log symptoms');

// A daily entry with milder nausea and a headache: worst level wins per symptom.
await R(`saveSymptomDay(${JSON.stringify(today)}, { nausea: 'mild', headache: 'mild' })`);
await R('renderSymptomsCard()');
t.check('worst nausea level wins', /Nausea \(moderate\)/.test(summary.textContent), summary.textContent);
t.check('daily entry symptom shows too', /Headache \(mild\)/.test(summary.textContent), summary.textContent);
t.eq('button edits the daily entry', btn.textContent, 'Edit today');

// A shot from another day does not count toward today.
await R(`dbPut(STORES.shots, { id: 'shot-0', when: '2020-01-01T12:00:00.000Z', dose: 2.5, sideEffects: { fatigue: 'severe' } })`);
await R('renderSymptomsCard()');
t.check('other day shot ignored', !/Fatigue/.test(summary.textContent), summary.textContent);

// Mood and appetite buttons tell screen readers which one is picked.
const el = { classList: { toggle() {} }, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } };
R('markSelected')(el, true);
t.eq('picked button reports pressed', el.attrs && el.attrs['aria-pressed'], 'true');

t.report();
