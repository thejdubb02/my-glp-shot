#!/usr/bin/env python3
"""Offline check of the app-wide daily totals: a signed-in account counts once
per UTC day however many requests or sessions it uses, the first request just
after UTC midnight counts the new day, sign-ins are counted, admins are not,
nothing per user is stored, and the admin activity endpoint reports 30 days.

Runs offline (temp DB, stub stripe) via apipatch.load_offline_api:
  /tmp/v/bin/python scripts/api-activity-selftest.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from apipatch import load_offline_api, patch  # noqa: E402

api = load_offline_api('mgs-activity-')
client = api.app.test_client()
fails = []


def check(ok, msg):
    print(('ok   ' if ok else 'FAIL ') + msg)
    if not ok:
        fails.append(msg)


def day_of(ts):
    return time.strftime('%Y-%m-%d', time.gmtime(ts))


def totals(day):
    with api.app.app_context():
        r = api.get_db().execute(
            'SELECT active_accounts, sign_ins FROM daily_activity WHERE day = ?', (day,)).fetchone()
    return (r[0], r[1]) if r else (0, 0)


def me(tok):
    return client.get('/api/me', headers={'Authorization': f'Bearer {tok}'}).status_code


now = api.now_ts()
today = day_of(now)
with api.app.app_context():
    db = api.get_db()
    mk = lambda email, admin=0: db.execute(
        'INSERT INTO users (email, password_hash, created_at, subscription_status, is_admin) VALUES (?,?,?,?,?)',
        (email, 'h', now, 'trial', admin)).lastrowid
    uid, uid_admin = mk('active@example.test'), mk('boss@example.test', 1)
    for tok, u in (('a' * 64, uid), ('b' * 64, uid), ('c' * 64, uid_admin)):
        db.execute('INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?,?,?,?)',
                   (tok, u, now, now + 86400))
    db.commit()

# Two sessions of one account, each past the touch interval twice: one count.
for tok in ('a' * 64, 'b' * 64, 'a' * 64):
    check(me(tok) == 200, '/api/me signed in')
    with api.app.app_context():
        db = api.get_db()
        db.execute('UPDATE sessions SET last_seen = ? WHERE token = ?', (max(now - 600, now - now % 86400), tok))
        db.commit()
check(totals(today)[0] == 1, f'account counted once today across sessions (got {totals(today)})')

me('c' * 64)
check(totals(today)[0] == 1, f'admin not counted (got {totals(today)})')

# Just after UTC midnight, last touch under five minutes ago: new day counts.
midnight = (now // 86400) * 86400 + 86400
with api.app.app_context():
    db = api.get_db()
    db.execute('UPDATE sessions SET last_seen = ?', (midnight - 60,))
    db.commit()
real_now = api.now_ts
patch('now_ts', lambda: midnight + 60)
me('a' * 64)
patch('now_ts', real_now)
check(totals(day_of(midnight))[0] == 1, f'just after midnight counts the new day (got {totals(day_of(midnight))})')

# A sign-in counts a sign-in and, for an account not yet seen today, the day.
with api.app.app_context():
    db = api.get_db()
    uid2 = mk('fresh@example.test')
    db.commit()
with api.app.test_request_context('/api/auth/login'):
    tok2 = api._create_session(uid2, 'h')
    api._create_session(uid, 'h')  # already counted today: sign-in only
    api._create_session(uid_admin, 'h')
check(me(tok2) == 200, 'new session works')
check(totals(today) == (2, 2), f'sign-ins 2, accounts 2, admin skipped (got {totals(today)})')

with api.app.app_context():
    cols = [r[1] for r in api.get_db().execute('PRAGMA table_info(daily_activity)')]
    old = api.get_db().execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name = 'user_active_days'").fetchone()[0]
check('user_id' not in cols and old == 0, f'no per-user activity stored (cols {cols})')

# Upgrade: a database from the per-account version loses that table on start.
with api.app.app_context():
    db = api.get_db()
    db.execute('CREATE TABLE user_active_days (user_id INTEGER NOT NULL, day TEXT NOT NULL, PRIMARY KEY (user_id, day))')
    db.execute('INSERT INTO user_active_days VALUES (?, ?)', (uid, today))
    db.commit()
api.init_db()
with api.app.app_context():
    gone = api.get_db().execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name = 'user_active_days'").fetchone()[0] == 0
check(gone, 'upgrade drops the old per-account table')

r = client.get('/api/admin/activity', headers={'Authorization': 'Bearer selftest-admin-token'})
d = r.get_json()['days']
check(r.status_code == 200 and len(d) == 30 and d[0] == {'day': today, 'activeAccounts': 2, 'signIns': 2},
      f'admin activity lists 30 days, today first (got {d[0]})')
check(client.get('/api/admin/activity').status_code in (401, 403), 'admin activity needs admin')

# Feature use comes from Umami custom events, stubbed here (no network).
def fake_umami(path, params=None):
    if params and params.get('type') == 'event':
        return [{'x': 'shot_logged', 'y': 7}, {'x': '', 'y': 1}]
    return {} if path.endswith('/stats') else []
patch('_umami_get', fake_umami)
ev = api._umami_website_payload('site-1', 'PWA')['topEvents']
check(ev == [{'name': 'shot_logged', 'count': 7}], f'top events from Umami, blank names dropped (got {ev})')

print(f'\n{len(fails)} failure(s)' if fails else '\nall passed')
sys.exit(1 if fails else 0)
