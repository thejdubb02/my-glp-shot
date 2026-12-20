#!/usr/bin/env node
// Theme self-test: applyTheme in js/settings-ui.js.
//
// Under "Match system" applyTheme used to remove data-theme, so on a dark
// phone the [data-theme="dark"] component styles never applied and parts of
// the app (the Premium banner) kept light-only colors on a dark background.
//
//   run via: bash scripts/run-tests.sh
import { loadApp, Assert } from './lib/app-harness.mjs';

const A = new Assert('theme');
const { sandbox, R } = await loadApp({ domMode: 'stub' });

let attr = null;
const root = R('document.documentElement');
root.setAttribute = (k, v) => { if (k === 'data-theme') attr = v; };
root.removeAttribute = (k) => { if (k === 'data-theme') attr = null; };

function themeFor(choice, systemDark) {
  sandbox.matchMedia = () => ({ matches: systemDark, addEventListener(){}, addListener(){} });
  attr = 'unset';
  R(`settings.theme = ${JSON.stringify(choice)}; applyTheme();`);
  return attr;
}

A.eq('system on a dark phone sets dark', themeFor('system', true), 'dark');
A.eq('system on a light phone sets light', themeFor('system', false), 'light');
A.eq('dark choice wins over a light phone', themeFor('dark', false), 'dark');
A.eq('light choice wins over a dark phone', themeFor('light', true), 'light');
A.report();
