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
}
console.log(pages.length + ' passed');
