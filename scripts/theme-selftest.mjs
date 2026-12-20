#!/usr/bin/env node
// Theme self-test: applyTheme in js/settings-ui.js.
//
// Under "Match system" applyTheme used to remove data-theme, so on a dark
// phone the [data-theme="dark"] component styles never applied and parts of
// the app (the Premium banner) kept light-only colors on a dark background.
//
//   run via: bash scripts/run-tests.sh
import { loadApp, Assert } from './lib/app-harness.mjs';
import fs from 'node:fs';
import vm from 'node:vm';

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

// theme-boot.js (privacy, terms, reset pages) must follow a live OS theme
// switch under "Match system", including on Safari before 14, whose
// MediaQueryList has addListener but no addEventListener.
function bootPage(saved, legacy) {
  const q = { matches: false };
  let fire = null;
  if (legacy) q.addListener = (fn) => { fire = fn; };
  else q.addEventListener = (ev, fn) => { if (ev === 'change') fire = fn; };
  let theme = null;
  vm.runInNewContext(fs.readFileSync(new URL('../web/app/theme-boot.js', import.meta.url), 'utf8'), {
    localStorage: { getItem: () => saved },
    window: { matchMedia: () => q },
    document: { documentElement: { setAttribute: (k, v) => { if (k === 'data-theme') theme = v; } } },
  });
  const before = theme;
  q.matches = true;
  if (fire) fire();
  return `${before}->${theme}`;
}
A.eq('boot page follows OS switch', bootPage(null, false), 'light->dark');
A.eq('boot page follows OS switch on old Safari', bootPage(null, true), 'light->dark');
A.eq('boot page keeps explicit light', bootPage('light', true), 'light->light');
A.report();
