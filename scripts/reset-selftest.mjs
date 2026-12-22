// The reset page sends the typed email with the new password.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const el = {};
const byId = (id) => (el[id] ||= { value: '', textContent: '', addEventListener(_, fn) { this.submit = fn; } });
let sent;
const ctx = vm.createContext({
  URLSearchParams,
  location: { hash: '#token=' + 'a'.repeat(64) },
  document: { getElementById: byId },
  IS_NATIVE: false,
  apiUrl: (p) => '/api/' + p,
  deriveAccountCreds: async () => ({ authToken: 'd'.repeat(64) }),
  fetch: async (_, opts) => { sent = JSON.parse(opts.body); return { ok: true, json: async () => ({}) }; },
  setTimeout: () => 0,
});
await vm.runInContext(readFileSync(new URL('../web/app/reset.js', import.meta.url), 'utf8'), ctx);
byId('reset-email').value = '  me@example.com ';
byId('reset-pw').value = 'pw';
await el['reset-form'].submit({ preventDefault() {} });
assert.equal(sent.email, 'me@example.com');
console.log('reset-selftest: passed');
