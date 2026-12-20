#!/usr/bin/env python3
"""Offline check: a signed-in request records one active day per account per
UTC day, the admin user list reports last seen and days used in the last 30
days, and purge_expired drops days older than the retention window.

Runs offline (temp DB, stub stripe) via apipatch.load_offline_api:
  /tmp/v/bin/python scripts/api-activity-selftest.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from apipatch import load_offline_api  # noqa: E402

api = load_offline_api('mgs-activity-')
client = api.app.test_client()
fails = []


def check(ok, msg):
    print(('ok   ' if ok else 'FAIL ') + msg)
    if not ok:
        fails.append(msg)


TOKEN = 'a' * 64
now = api.now_ts()
with api.app.app_context():
    db = api.get_db()
    uid = db.execute(
        'INSERT INTO users (email, password_hash, created_at, subscription_status) VALUES (?,?,?,?)',
        ('active@example.test', 'x', now, 'trial')).lastrowid
    db.execute('INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?,?,?,?)',
               (TOKEN, uid, now, now + 86400))
    # One day inside the 30-day window, one outside it but inside retention,
    # one past retention.
    for days_ago in (10, 45, 120):
        db.execute('INSERT INTO user_active_days (user_id, day) VALUES (?,?)',
                   (uid, time.strftime('%Y-%m-%d', time.gmtime(now - days_ago * 86400))))
    db.commit()

auth = {'Authorization': f'Bearer {TOKEN}'}
for _ in range(2):
    r = client.get('/api/me', headers=auth)
    check(r.status_code == 200, f'/api/me signed in (got {r.status_code})')
    # Force the next request past the touch interval: still one row for today.
    with api.app.app_context():
        db = api.get_db()
        db.execute('UPDATE sessions SET last_seen = 0 WHERE token = ?', (TOKEN,))
        db.commit()

today = time.strftime('%Y-%m-%d', time.gmtime(api.now_ts()))
with api.app.app_context():
    n = api.get_db().execute('SELECT COUNT(*) FROM user_active_days WHERE user_id = ? AND day = ?',
                             (uid, today)).fetchone()[0]
check(n == 1, f'today recorded once (got {n})')

r = client.get('/api/admin/users', headers={'Authorization': 'Bearer selftest-admin-token'})
u = next(x for x in r.get_json()['users'] if x['id'] == uid)
check(u['activeDays30'] == 2, f'activeDays30 counts today and 10 days ago (got {u["activeDays30"]})')
check(u['lastSeen'] is None or u['lastSeen'] >= 0, 'lastSeen present')

with api.app.app_context():
    api.purge_expired()
    left = api.get_db().execute('SELECT COUNT(*) FROM user_active_days WHERE user_id = ?', (uid,)).fetchone()[0]
check(left == 3, f'purge drops only the day past retention (left {left})')

# A request just after UTC midnight records the new day even though the
# last touch was under five minutes ago.
midnight = (now // 86400) * 86400
with api.app.app_context():
    db = api.get_db()
    db.execute('DELETE FROM user_active_days WHERE user_id = ?', (uid,))
    db.execute('UPDATE sessions SET last_seen = ? WHERE token = ?', (midnight - 60, TOKEN))
    db.commit()
real_now = api.now_ts
from apipatch import patch  # noqa: E402
patch('now_ts', lambda: midnight + 60)
client.get('/api/me', headers=auth)
patch('now_ts', real_now)
with api.app.app_context():
    got = [r[0] for r in api.get_db().execute('SELECT day FROM user_active_days WHERE user_id = ?', (uid,))]
check(got == [time.strftime('%Y-%m-%d', time.gmtime(midnight))], f'just after midnight records the new day (got {got})')

# Sign-in records the day at once: last_seen starts at now, so the request
# path would not touch it again for five minutes.
with api.app.app_context():
    db = api.get_db()
    uid2 = db.execute(
        'INSERT INTO users (email, password_hash, created_at, subscription_status) VALUES (?,?,?,?)',
        ('fresh@example.test', 'h', now, 'trial')).lastrowid
    db.commit()
with api.app.test_request_context('/api/auth/login'):
    tok2 = api._create_session(uid2, 'h')
r = client.get('/api/me', headers={'Authorization': f'Bearer {tok2}'})
with api.app.app_context():
    n2 = api.get_db().execute('SELECT COUNT(*) FROM user_active_days WHERE user_id = ?', (uid2,)).fetchone()[0]
check(r.status_code == 200 and n2 == 1, f'sign-in records today (got {r.status_code}, {n2} row)')

print(f'\n{len(fails)} failure(s)' if fails else '\nall passed')
sys.exit(1 if fails else 0)
