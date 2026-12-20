#!/usr/bin/env python3
"""Offline test: account delete (self and admin) must never orphan a Stripe sub.

Imports api/app.py against a temp SQLite DB with dummy keys and stubs
stripe.Subscription.delete, so nothing touches the network.

Run with a venv built from api/requirements.txt:
  python3 -m venv /tmp/v && /tmp/v/bin/pip install -q -r api/requirements.txt
  /tmp/v/bin/python scripts/api-delete-selftest.py
"""
import os
import secrets
import sys
import tempfile

tmp = tempfile.mkdtemp(prefix='mgs-delete-test-')
os.environ.update({
    'MGS_DB': os.path.join(tmp, 'api.db'),
    'STRIPE_API_KEY': 'sk_live_dummy',
    'STRIPE_PRICE_MONTHLY': 'price_m_dummy',
    'STRIPE_PRICE_YEARLY': 'price_y_dummy',
    'STRIPE_API_KEY_TEST': 'sk_test_dummy',
    'MGS_ADMIN_TOKEN': 'admin-dummy-token',
    'RESEND_API_KEY': '',
    'OPENROUTER_API_KEY': '',
    'HERALD_URL': '',
})
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'api'))

import sqlite3  # noqa: E402
import stripe  # noqa: E402
import app as api  # noqa: E402
from apipatch import patch  # noqa: E402

calls = []
behaviour = {}  # sub_id -> exception to raise


def fake_delete(sub_id, **kw):
    calls.append((sub_id, kw.get('api_key')))
    if sub_id in behaviour:
        raise behaviour[sub_id]
    return {'id': sub_id, 'status': 'canceled'}


stripe.Subscription.delete = fake_delete


class Pages:
    def __init__(self, data):
        self.data = data

    def auto_paging_iter(self):
        return iter(self.data)


# Default: no open checkouts. Tests below override these.
stripe.checkout.Session.list = lambda **kw: Pages([])
client = api.app.test_client()
ADMIN = {'Authorization': 'Bearer admin-dummy-token'}


def db():
    c = sqlite3.connect(os.environ['MGS_DB'])
    c.row_factory = sqlite3.Row
    return c


def make_user(live_sub=None, test_sub=None):
    email = f'u{secrets.token_hex(4)}@example.com'
    token = secrets.token_hex(32)
    with db() as c:
        uid = c.execute(
            """INSERT INTO users (email, password_hash, created_at, subscription_status,
                                  stripe_subscription_id, stripe_subscription_id_test)
               VALUES (?, 'x', ?, 'premium', ?, ?)""",
            (email, api.now_ts(), live_sub, test_sub)).lastrowid
        c.execute('INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)',
                  (token, uid, api.now_ts(), api.now_ts() + 3600))
    return uid, token


def exists(uid):
    with db() as c:
        return c.execute('SELECT 1 FROM users WHERE id = ?', (uid,)).fetchone() is not None


def self_delete(uid, token):
    return client.delete('/api/me', headers={'Authorization': 'Bearer ' + token})


def admin_delete(uid, token):
    return client.delete(f'/api/admin/users/{uid}', headers=ADMIN)


failures = []


def check(name, cond):
    print(('ok   ' if cond else 'FAIL ') + name)
    if not cond:
        failures.append(name)


for label, do_delete in (('self', self_delete), ('admin', admin_delete)):
    # Cancel succeeds -> live and test subs cancelled with their own keys, user gone.
    calls.clear()
    live, test = f'sub_live_{label}', f'sub_test_{label}'
    uid, tok = make_user(live, test)
    r = do_delete(uid, tok)
    check(f'{label}: cancel ok -> 200', r.status_code == 200)
    check(f'{label}: cancel ok -> user deleted', not exists(uid))
    check(f'{label}: live sub cancelled with live key', (live, 'sk_live_dummy') in calls)
    check(f'{label}: test sub cancelled with test key', (test, 'sk_test_dummy') in calls)

    # Live cancel fails -> 502, user kept.
    bad = f'sub_bad_{label}'
    behaviour[bad] = stripe.APIConnectionError('network down')
    uid, tok = make_user(bad)
    r = do_delete(uid, tok)
    check(f'{label}: cancel error -> 502', r.status_code == 502)
    check(f'{label}: cancel error -> message shown', bool((r.get_json() or {}).get('message')))
    check(f'{label}: cancel error -> user row still there', exists(uid))

    # Test-mode cancel fails -> also refused.
    badt = f'sub_badtest_{label}'
    behaviour[badt] = stripe.APIError('stripe 500')
    uid, tok = make_user(None, badt)
    r = do_delete(uid, tok)
    check(f'{label}: test-sub cancel error -> 502 and user kept', r.status_code == 502 and exists(uid))

    # Already gone / already canceled -> fine, user deleted.
    gone, canceled = f'sub_gone_{label}', f'sub_canceled_{label}'
    behaviour[gone] = stripe.InvalidRequestError(f'No such subscription: {gone}', 'id', code='resource_missing')
    behaviour[canceled] = stripe.InvalidRequestError(
        'A canceled subscription can only update its cancellation_details and metadata.', None)
    uid, tok = make_user(gone, canceled)
    r = do_delete(uid, tok)
    check(f'{label}: already canceled -> 200 and user deleted', r.status_code == 200 and not exists(uid))

# #29: a missing price setting must not skip the cancel. Cancelling needs only the key.
calls.clear()
patch('STRIPE_PRICE_MONTHLY', '')
uid, tok = make_user('sub_noprice')
r = self_delete(uid, tok)
check('no price env: live sub still cancelled', ('sub_noprice', 'sk_live_dummy') in calls)
check('no price env: user deleted', r.status_code == 200 and not exists(uid))
patch('STRIPE_PRICE_MONTHLY', 'price_m_dummy')

# #29: no API key at all with a sub on file -> refuse, never drop a paying user.
patch('STRIPE_API_KEY', '')
uid, tok = make_user('sub_nokey')
r = self_delete(uid, tok)
check('no API key: delete refused, user kept', r.status_code == 502 and exists(uid))

# A customer id with no sub on file still needs the key: Stripe may hold an
# untracked live sub (#27) that deletion would leave billing.
uid, tok = make_user(None)
with db() as c:
    c.execute("UPDATE users SET stripe_customer_id = 'cus_nokey' WHERE id = ?", (uid,))
r = self_delete(uid, tok)
check('no API key, customer on file: delete refused, user kept', r.status_code == 502 and exists(uid))
patch('STRIPE_API_KEY', 'sk_live_dummy')

# A test sub with no test key: refuse rather than leave it firing webhooks.
patch('STRIPE_API_KEY_TEST', '')
uid, tok = make_user(None)
with db() as c:
    c.execute("UPDATE users SET stripe_subscription_id_test = 'sub_test_nokey' WHERE id = ?", (uid,))
r = self_delete(uid, tok)
check('no test key, test sub on file: delete refused, user kept', r.status_code == 502 and exists(uid))
patch('STRIPE_API_KEY_TEST', 'sk_test_dummy')


# #27: a second live sub only Stripe knows about is cancelled too.
class Listed:
    data = [{'id': 'sub_tracked', 'status': 'active'}, {'id': 'sub_extra', 'status': 'active'},
            {'id': 'sub_dead', 'status': 'canceled'}]

    def auto_paging_iter(self):
        return iter(self.data)


stripe.Subscription.list = lambda **kw: Listed()
calls.clear()
uid, tok = make_user('sub_tracked')
with db() as c:
    c.execute("UPDATE users SET stripe_customer_id = 'cus_x' WHERE id = ?", (uid,))
r = self_delete(uid, tok)
check('duplicate sub: untracked live sub cancelled', ('sub_extra', 'sk_live_dummy') in calls)
check('duplicate sub: tracked sub cancelled once', [c for c in calls if c[0] == 'sub_tracked'] == [('sub_tracked', 'sk_live_dummy')])
check('duplicate sub: dead sub left alone', not any(c[0] == 'sub_dead' for c in calls))
check('duplicate sub: user deleted', r.status_code == 200 and not exists(uid))


def list_fails(**kw):
    raise stripe.APIConnectionError('down')


stripe.Subscription.list = list_fails
uid, tok = make_user('sub_y')
with db() as c:
    c.execute("UPDATE users SET stripe_customer_id = 'cus_y' WHERE id = ?", (uid,))
r = self_delete(uid, tok)
check('sub list error: delete refused, user kept', r.status_code == 502 and exists(uid))


# Later pages are fetched lazily while iterating: a failure there must refuse too.
class PageFails:
    def auto_paging_iter(self):
        yield {'id': 'sub_p1', 'status': 'active'}
        raise stripe.APIConnectionError('page 2 down')


stripe.Subscription.list = lambda **kw: PageFails()
calls.clear()
uid, tok = make_user('sub_z')
with db() as c:
    c.execute("UPDATE users SET stripe_customer_id = 'cus_z' WHERE id = ?", (uid,))
r = self_delete(uid, tok)
check('later page error: delete refused, user kept', r.status_code == 502 and exists(uid))
check('later page error: nothing cancelled', calls == [])

# An open checkout must be closed before the sub list, or a customer can pay it
# after deletion and get a billable sub with no account.
order = []
stripe.Subscription.list = lambda **kw: order.append('subs') or Pages([])
stripe.checkout.Session.list = lambda **kw: Pages([{'id': 'cs_open'}] if kw.get('customer') == 'cus_c' else [])
stripe.checkout.Session.expire = lambda sid, **kw: order.append(('expire', sid, kw.get('api_key')))
uid, tok = make_user()
with db() as c:
    c.execute("UPDATE users SET stripe_customer_id = 'cus_c' WHERE id = ?", (uid,))
r = self_delete(uid, tok)
check('open checkout: expired with live key', ('expire', 'cs_open', 'sk_live_dummy') in order)
check('open checkout: expired before sub list', order[:1] == [('expire', 'cs_open', 'sk_live_dummy')] and 'subs' in order)
check('open checkout: user deleted', r.status_code == 200 and not exists(uid))


def expire_fails(sid, **kw):
    raise stripe.InvalidRequestError('cannot expire', None)


stripe.checkout.Session.expire = expire_fails
for status, refused in (('open', True), ('complete', False)):
    stripe.checkout.Session.retrieve = lambda sid, status=status, **kw: {'id': sid, 'status': status}
    uid, tok = make_user()
    with db() as c:
        c.execute("UPDATE users SET stripe_customer_id = 'cus_c' WHERE id = ?", (uid,))
    r = self_delete(uid, tok)
    if refused:
        check('checkout expire fails, still open: delete refused', r.status_code == 502 and exists(uid))
    else:
        check('checkout expire fails, already paid: user deleted', r.status_code == 200 and not exists(uid))


def checkout_list_fails(**kw):
    raise stripe.APIConnectionError('down')


stripe.checkout.Session.list = checkout_list_fails
uid, tok = make_user()
with db() as c:
    c.execute("UPDATE users SET stripe_customer_id = 'cus_c' WHERE id = ?", (uid,))
r = self_delete(uid, tok)
check('checkout list error: delete refused, user kept', r.status_code == 502 and exists(uid))

# A checkout paid while deletion ran: its webhook found the user, so only a
# sweep after the rows are gone catches the new sub.
stripe.checkout.Session.list = lambda **kw: Pages([])
sweeps = []


def late_list(**kw):
    sweeps.append(kw.get('customer'))
    return Pages([] if len(sweeps) == 1 else [{'id': 'sub_late', 'status': 'active'}])


stripe.Subscription.list = late_list
calls.clear()
uid, tok = make_user()
with db() as c:
    c.execute("UPDATE users SET stripe_customer_id = 'cus_late' WHERE id = ?", (uid,))
r = self_delete(uid, tok)
check('late sub: user deleted', r.status_code == 200 and not exists(uid))
check('late sub: swept after delete and cancelled', sweeps == ['cus_late', 'cus_late'] and ('sub_late', 'sk_live_dummy') in calls)

# A checkout stores a brand new customer id after deletion's last read but
# before its row deletes take the write lock: the sweep must use the id the
# row held when it was deleted. The trace hook writes from a second
# connection just as the first delete statement starts.
listed_for = []
stripe.Subscription.list = lambda **kw: (listed_for.append(kw.get('customer')), Pages([]))[1]
uid, tok = make_user('sub_first')
real_connect = sqlite3.connect
fired = []


def racing_connect(*a, **kw):
    conn = real_connect(*a, **kw)

    def on_stmt(sql):
        if sql.startswith('DELETE FROM share_links') and not fired:
            fired.append(1)
            with real_connect(os.environ['MGS_DB']) as c:
                c.execute("UPDATE users SET stripe_customer_id = 'cus_new' WHERE id = ?", (uid,))
    conn.set_trace_callback(on_stmt)
    return conn


sqlite3.connect = racing_connect
try:
    r = client.delete('/api/me', headers={'Authorization': 'Bearer ' + tok})
finally:
    sqlite3.connect = real_connect
check('new customer mid-delete: user deleted and new customer swept',
      fired and r.status_code == 200 and not exists(uid) and listed_for == ['cus_new'])

# A late webhook relinks the row to another customer while deletion runs:
# the sweep covers the customer held at the start as well as the final one.
listed_for.clear()
fired.clear()
uid, tok = make_user('sub_first2')
with db() as c:
    c.execute("UPDATE users SET stripe_customer_id = 'cus_start' WHERE id = ?", (uid,))
sqlite3.connect = racing_connect
try:
    r = client.delete('/api/me', headers={'Authorization': 'Bearer ' + tok})
finally:
    sqlite3.connect = real_connect
check('relinked mid-delete: both customers swept',
      fired and r.status_code == 200 and not exists(uid)
      and listed_for[0] == 'cus_start' and sorted(listed_for[1:]) == ['cus_new', 'cus_start'])

# Listing the starting customer fails in the sweep: the final customer is
# still swept and its live sub cancelled.
listed_for.clear()
fired.clear()
calls.clear()


def start_sweep_fails(**kw):
    cust = kw.get('customer')
    listed_for.append(cust)
    if cust == 'cus_start' and len(listed_for) > 1:
        raise stripe.APIConnectionError('down')
    return Pages([{'id': 'sub_on_new', 'status': 'active'}] if cust == 'cus_new' else [])


stripe.Subscription.list = start_sweep_fails
uid, tok = make_user('sub_first3')
with db() as c:
    c.execute("UPDATE users SET stripe_customer_id = 'cus_start' WHERE id = ?", (uid,))
sqlite3.connect = racing_connect
try:
    r = client.delete('/api/me', headers={'Authorization': 'Bearer ' + tok})
finally:
    sqlite3.connect = real_connect
check('one customer sweep fails: other still swept',
      fired and r.status_code == 200 and not exists(uid) and ('sub_on_new', 'sk_live_dummy') in calls)
stripe.Subscription.list = lambda **kw: (listed_for.append(kw.get('customer')), Pages([]))[1]

pings = []
patch('notify_herald', lambda *a, **k: pings.append(a))
sweeps.clear()


def sweep_fails(**kw):
    sweeps.append(1)
    if len(sweeps) > 1:
        raise stripe.APIConnectionError('down')
    return Pages([])


stripe.Subscription.list = sweep_fails
uid, tok = make_user()
with db() as c:
    c.execute("UPDATE users SET stripe_customer_id = 'cus_sw' WHERE id = ?", (uid,))
r = self_delete(uid, tok)
check('sweep error: user still deleted, operator pinged', r.status_code == 200 and not exists(uid) and len(pings) == 1)

print(f'\n{len(failures)} failure(s)')
sys.exit(1 if failures else 0)
