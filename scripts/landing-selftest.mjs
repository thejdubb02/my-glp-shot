// The marketing host serves web/landing at / and maps /app/ to web/app.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, existsSync } from 'node:fs';
import { resolve } from 'node:path';

const root = new URL('../web/landing/', import.meta.url);
const pages = readdirSync(root).filter(name => name.endsWith('.html'));
for (const name of pages) {
  const html = readFileSync(new URL(name, root), 'utf8');
  const links = [...html.matchAll(/<link rel="stylesheet" href="([^"]+)"/g)];
  assert.ok(links.length, name + ' needs a stylesheet');
  for (const [, href] of links) {
    const { pathname } = new URL(href, 'https://myglpshot.com/' + name);
    const folder = pathname.startsWith('/app/') ? '../' : './';
    assert.ok(existsSync(resolve(root.pathname, folder + pathname)), name + ' missing ' + href);
  }
  const ldBlocks = [...html.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)];
  for (const [, raw] of ldBlocks) {
    assert.doesNotThrow(() => JSON.parse(raw), name + ' has invalid JSON-LD');
  }
}

for (const name of ['delete-account.html', 'security.html']) {
  const html = readFileSync(new URL(name, root), 'utf8');
  const schemas = [...html.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)]
    .map(([, raw]) => JSON.parse(raw));
  const faq = schemas.find(s => s['@type'] === 'FAQPage');
  assert.ok(faq && Array.isArray(faq.mainEntity) && faq.mainEntity.length >= 3, name + ' needs FAQPage schema');
  for (const q of faq.mainEntity) {
    assert.equal(q['@type'], 'Question', name + ' FAQ item must be Question');
    assert.ok(q.name && q.acceptedAnswer?.['@type'] === 'Answer' && q.acceptedAnswer?.text, name + ' FAQ answer incomplete');
  }
}

for (const name of ['vs-pep.html', 'vs-myfitnesspal.html', 'vs-careclinic.html', 'delete-account.html']) {
  const html = readFileSync(new URL(name, root), 'utf8');
  const afterH1 = html.split(/<\/h1>/i)[1] || '';
  const match = afterH1.match(/<p(?:\s+class="(?!muted)[^"]*")?>([\s\S]*?)<\/p>/i);
  assert.ok(match, name + ' needs an opening paragraph after h1');
  const text = match[1].replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim();
  const sentences = text.split(/[.!?]+(?:\s|$)/).filter(Boolean);
  assert.ok(text.length >= 40 && text.length <= 320, `${name} opening length ${text.length} out of 40-320 range`);
  assert.ok(sentences.length >= 1 && sentences.length <= 3, `${name} opening sentences ${sentences.length} out of 1-3 range`);
}

for (const file of ['llms.txt', 'llms-full.txt']) {
  const txt = readFileSync(new URL(file, root), 'utf8');
  assert.ok(!/[\u2013\u2014\u2026]/.test(txt), file + ' must not contain en/em dashes or ellipsis');
  assert.ok(txt.includes('https://myglpshot.com/delete-account.html'), file + ' must link delete-account.html');
  assert.ok(!/MeAgain[^\n]*telehealth|Telehealth[^\n]*MeAgain/i.test(txt), file + ' has stale MeAgain telehealth claim');
  assert.ok(!/marketing site only \(not in-app behavior\)/i.test(txt), file + ' has stale Umami scope claim');
}

for (const file of ['delete-account.html', 'security.html', 'llms.txt']) {
  const txt = readFileSync(new URL(file, root), 'utf8');
  assert.ok(txt.includes('Delete my account') && txt.includes('Danger zone'), file + ' must use live Delete my account control label');
  assert.ok(!txt.includes('Delete account and all cloud data'), file + ' must not use stale deletion button label');
}

console.log(pages.length + ' passed');
