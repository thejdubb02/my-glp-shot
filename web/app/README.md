# My GLP Shot — PWA

The app itself, served as static files by nginx at **https://app.myglpshot.com**.
No build step: what is in this directory is what ships. The Android app bundles a
copy made by `scripts/build-native-www.sh`.

## Files

```
index.html            app shell — every view lives here, toggled by showView()
data.js               static tables and config, no behaviour
js/                   the app, one file per feature, loaded in the order index.html lists
styles.css            theme + 20 colour variants
sw.js                 service worker — offline shell, push handler
theme-boot.js         applies the saved theme before the page paints
manifest.webmanifest  install metadata
view.html, view.js    doctor share viewer (decrypts in the browser)
reset.html, reset.js  password reset
privacy.html          privacy policy, next to terms.html
icons/                generated — see scripts/build-icons.py, logo.svg is the master
screenshots/          referenced by the manifest
store/                store listing art
lib/chart.min.js      bundled Chart.js, no CDN
```

## How data flows

**Local first.** Everything lives in IndexedDB on the device and works with no
account and no network. An account adds an encrypted cloud copy on top; it is
never the source of truth while the app is running.

**Crypto.** `deriveAccountCreds()` runs PBKDF2-SHA-256 (600k iterations, salt =
SHA-256 of `myglpshot-v1:<email>`) to derive 512 bits from the master password.
The first 256 become an AES-GCM key that never leaves the device; the last 256
become the auth token the server bcrypts. The server holds ciphertext and hashes
— it cannot read a single entry.

**Sync is a merge, never a replace.** Records carry a stable `uid` (stamped in
`dbAdd`), and `mergeStore()` matches on uid, or on a content key when one side
is a legacy row (no uid, or a `ck-` uid derived from the content key), so rows
written before uids existed still dedupe while two distinct entries that share a
content key are both kept. A pull never clears a store first. It removes rows
for a recorded deletion (a tombstone, kept 180 days). If the device's last
successful push is more than 180 days old, and the cloud copy has the same
payload version as that push, it also removes rows the push had uploaded that
are no longer in the cloud copy.

**Payloads are gzipped before encryption**, behind an `MGSZ1:` magic header, with
a fallback for blobs written before that existed. Base64 goes through
`bytesToBase64()` — the obvious `btoa(String.fromCharCode(...bytes))` overflows
the call stack at ~124 KB and silently killed sync for anyone with real history.

**Reminders are server-sent.** In-page timers only fire while a tab is open. The
client computes fire times locally and uploads `{kind, fireAt}` pairs only; the
notification wording is chosen server-side from a fixed list. The server learns
the kind of reminder and when to send it.

## Working on it

- When shipped files change, bump the version in `data.js`, `sw.js` (`CACHE`),
  `package.json` and `android/app/build.gradle` together, or clients keep the
  old bundle. A test checks they match.
- A new script file also goes in the `CRITICAL` list in `sw.js`, and loads after
  `data.js`.
- Regenerate icons with `scripts/build-icons.py` after editing `icons/logo.svg`;
  never hand-edit the PNGs.
- Social cards come from `scripts/build-social-cards.py`.
- Treat import files and cloud payloads as untrusted input: sanitise on the way
  in and escape on the way out.
- Run `bash scripts/run-tests.sh` before committing.

## Privacy

Health entries leave the device only through cloud backup or a doctor share
link, and both are end-to-end encrypted. Do not add any path that sends plaintext
health data off the device.

## License

MIT.
