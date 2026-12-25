#!/usr/bin/env node
// Session-restore self-test: with a saved account, launch shows the logo, not
// the sign-in form, while restore runs.
//
//   run via: bash scripts/run-tests.sh
import { loadApp, Assert, readAppSource } from './lib/app-harness.mjs';

const A = new Assert('session-restore');
const { R } = await loadApp();
const src = readAppSource();

A.check('saved account: form hidden while restoring',
  /getItem\('mgs_last_user'\)[\s\S]{0,120}classList\.add\('restoring'\)/.test(src));
A.check('form comes back if the server never answers',
  /setTimeout\(\(\) => authViewEl\.classList\.remove\('restoring'\), \d+\)/.test(src));
A.check('form comes back after restore, success or failure',
  /session restore failed[^\n]*onAccountChanged\(\); \}\)\n\s*\.finally\([^\n]*classList\.remove\('restoring'\)/.test(src));
A.eq('gate reads the same key account.js writes', R('LAST_USER_KEY'), 'mgs_last_user');

A.report();
