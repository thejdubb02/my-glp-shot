# My GLP Shot

Privacy-first GLP-1 and peptide injection tracker. A web app (PWA) that works
offline, with optional end-to-end encrypted cloud sync and an Android build.

**Live:** https://myglpshot.com (app: https://app.myglpshot.com)

## Features

- **Free:** shot log, body map and heatmap, weight chart, side effects, mood,
  streaks, reconstitution calculator, reminders, encrypted backup and sync.
- **Premium** ($1.99/month or $19.99/year, 14-day trial): pen and vial supply,
  body measurements, lab numbers, spending, plateau detection, extra insights,
  trial benchmarks, color themes, PDF report, doctor share link.

## Privacy

- Your tracker works without an account. Data stays on your device.
- With an account, data is encrypted in the browser before upload. The server
  stores ciphertext and a password hash, and cannot read your entries.
- Reminders send the server only a reminder type and a time.
- The website counts page views and feature use with self-hosted Umami. The
  Android app has no analytics.
- If you forget your password, the cloud copy cannot be recovered. Data on your
  device is not affected.
- This is a consumer tool, not a HIPAA-covered service.

## Layout

```
web/       app (web/app), landing site (web/landing) and admin page (web/admin)
api/       Flask and SQLite backend
android/   Capacitor shell for the Android app
docker/    docker-compose.yml (the Dockerfile is in api/)
deploy/    nginx configuration
scripts/   tests and admin tools
docs/      internal notes and specs
content/   site copy
```

Frontend: plain HTML, CSS and JavaScript, Chart.js, IndexedDB, Web Crypto. No
framework and no build step. Backend: Python 3.11, Flask, SQLite, Docker.
Crypto: PBKDF2-SHA-256 (600,000 iterations) and AES-GCM 256.

## Tests

Client tests run in Node against the real app code, with no browser:

```
bash scripts/run-tests.sh
```

API tests run offline against a temporary database:

```
python3 -m venv /tmp/mgs-venv && /tmp/mgs-venv/bin/pip install -r api/requirements.txt
for f in scripts/api-*-selftest.py scripts/push-selftest.py; do PYTHONPATH=api /tmp/mgs-venv/bin/python "$f"; done
```

`scripts/api-selftest.py` checks a running server
(`--base URL --admin-token TOKEN`).

## License

[MIT](LICENSE).
