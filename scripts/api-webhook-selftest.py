#!/usr/bin/env python3
"""Offline selftest for the Stripe webhook idempotency record (issue #12).

Imports api/app.py against a temp SQLite DB, stubs the stripe signature check
and Subscription.retrieve (no network), and drives both webhooks with the Flask
test client. Run with a venv built from api/requirements.txt:

    /tmp/v/bin/python scripts/api-webhook-selftest.py
"""
import json
import os
import sqlite3
import sys
import tempfile
import fcntl
import threading
import time

tmp = tempfile.mkdtemp(prefix='mgs-webhook-')
os.environ.update(
    MGS_DB=os.path.join(tmp, 'api.db'),
    STRIPE_API_KEY='sk_dummy',
    STRIPE_WEBHOOK_SECRET='whsec_dummy',
    STRIPE_API_KEY_TEST='sk_test_dummy',
    STRIPE_WEBHOOK_SECRET_TEST='whsec_test_dummy',
    HERALD_URL='',
)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'api'))
import app as api  # noqa: E402
from apipatch import patch  # noqa: E402

api.stripe.Webhook.construct_event = lambda payload, *_: json.loads(payload)


class WorkerKilled(BaseException):
    """Stands in for a killed worker: escapes `except Exception` like SIGKILL would."""


calls = []
retrieve_mode = {'value': 'ok'}


def fake_retrieve(sub_id, **_):
    calls.append(sub_id)
    if retrieve_mode['value'] == 'kill':
        raise WorkerKilled()
    if retrieve_mode['value'] == 'raise':
        raise RuntimeError('stripe down')
    return {'id': sub_id, 'customer': 'cus_1', 'status': 'active',
            'current_period_end': 4_000_000_000, 'metadata': {}}


api.stripe.Subscription.retrieve = fake_retrieve
client = api.app.test_client()


def db():
    return api.sqlite3.connect(os.environ['MGS_DB'])


def reset():
    with db() as c:
        c.execute('DELETE FROM stripe_events')
        c.execute('DELETE FROM users')
        c.execute("""INSERT INTO users (id, email, password_hash, created_at, subscription_status,
                     stripe_customer_id, stripe_customer_id_test)
                     VALUES (1, 'a@example.com', 'x', 0, 'free', 'cus_1', 'cus_1')""")
    calls.clear()


def post(path, event):
    try:
        return client.post(path, data=json.dumps(event), headers={'Stripe-Signature': 'stub'})
    except WorkerKilled:
        return None


def event_rows():
    with db() as c:
        return [r[0] for r in c.execute('SELECT id FROM stripe_events')]


def user(col):
    with db() as c:
        return c.execute(f'SELECT {col} FROM users WHERE id = 1').fetchone()[0]


SUB_EVENT = {'id': 'evt_1', 'type': 'customer.subscription.updated',
             'data': {'object': {'id': 'sub_1', 'customer': 'cus_1'}}}


def test_killed_mid_handler_then_retry_applies():
    reset()
    retrieve_mode['value'] = 'kill'
    assert post('/api/stripe/webhook', SUB_EVENT) is None
    assert event_rows() == [], f'killed handler left a claim: {event_rows()}'
    retrieve_mode['value'] = 'ok'
    r = post('/api/stripe/webhook', SUB_EVENT)
    assert r.status_code == 200 and not r.get_json().get('duplicate'), r.get_json()
    assert user('subscription_status') == 'premium'
    assert event_rows() == ['evt_1']


def test_handler_error_returns_500_and_leaves_no_row():
    reset()
    retrieve_mode['value'] = 'raise'
    r = post('/api/stripe/webhook', SUB_EVENT)
    assert r.status_code == 500
    assert event_rows() == []
    retrieve_mode['value'] = 'ok'
    assert post('/api/stripe/webhook', SUB_EVENT).status_code == 200
    assert user('subscription_status') == 'premium'


def test_successful_event_replayed_is_noop():
    reset()
    retrieve_mode['value'] = 'ok'
    assert post('/api/stripe/webhook', SUB_EVENT).status_code == 200
    with db() as c:
        c.execute("UPDATE users SET subscription_status = 'free' WHERE id = 1")
    r = post('/api/stripe/webhook', SUB_EVENT)
    assert r.get_json().get('duplicate') is True, r.get_json()
    assert calls == ['sub_1'], f'replay ran the handler again: {calls}'
    assert user('subscription_status') == 'free'


TEST_SUB_EVENT = {'id': 'evt_3', 'type': 'customer.subscription.updated',
                  'data': {'object': {'id': 'sub_1', 'customer': 'cus_1', 'status': 'active',
                                      'current_period_end': 4_000_000_000, 'metadata': {}}}}


def test_test_mode_concurrent_duplicate_is_excluded():
    # Test mode applies the event snapshot, so a duplicate delivered while the
    # first copy is still running must be refused, or it could land late and
    # roll back a newer event.
    reset()
    inner = []
    real = api._apply_subscription_test

    def apply_with_duplicate(sub):
        if not inner:
            inner.append(None)  # set first so the nested delivery does not recurse
            inner[0] = post('/api/stripe/webhook/test', TEST_SUB_EVENT).get_json()
        real(sub)

    patch('_apply_subscription_test', apply_with_duplicate)
    try:
        assert post('/api/stripe/webhook/test', TEST_SUB_EVENT).status_code == 200
    finally:
        patch('_apply_subscription_test', real)
    assert inner[0].get('duplicate') is True, f'concurrent duplicate ran: {inner[0]}'
    assert user('test_subscription_status') == 'premium'
    assert event_rows() == ['TEST:evt_3']

def test_stale_fetch_cannot_move_paid_through_backwards():
    # #28: two handlers for the same sub finish out of order. The older fetch
    # (period end about now) lands last and must not cut off a paying user.
    reset()
    retrieve_mode['value'] = 'ok'
    assert post('/api/stripe/webhook', SUB_EVENT).status_code == 200
    assert user('premium_until') == 4_000_000_000
    stale = dict(SUB_EVENT, id='evt_stale')
    real = api.stripe.Subscription.retrieve
    api.stripe.Subscription.retrieve = lambda sid, **_: {
        'id': sid, 'customer': 'cus_1', 'status': 'active',
        'current_period_end': api.now_ts(), 'metadata': {}}
    try:
        assert post('/api/stripe/webhook', stale).status_code == 200
    finally:
        api.stripe.Subscription.retrieve = real
    assert user('premium_until') == 4_000_000_000, user('premium_until')


def test_second_live_sub_pings_operator():
    # #27: a different live sub replacing the one on file means a possible double charge.
    reset()
    pings = []
    real = api.notify_herald
    patch('notify_herald', lambda *a: pings.append(a))
    try:
        with db() as c:
            c.execute("UPDATE users SET stripe_subscription_id = 'sub_old' WHERE id = 1")
        assert post('/api/stripe/webhook', SUB_EVENT).status_code == 200
    finally:
        patch('notify_herald', real)
    assert any(p[0] == 'money' and 'sub_old' in p[2] and 'sub_1' in p[2] for p in pings), pings


def test_test_mode_late_cancel_of_old_sub_is_ignored():
    # #31: new test sub is active, then a delayed cancel for the old one arrives.
    reset()
    new = {'id': 'evt_new', 'type': 'customer.subscription.updated',
           'data': {'object': {'id': 'sub_new', 'customer': 'cus_1', 'status': 'active',
                               'current_period_end': 4_000_000_000, 'metadata': {}}}}
    old = {'id': 'evt_old', 'type': 'customer.subscription.deleted',
           'data': {'object': {'id': 'sub_old', 'customer': 'cus_1', 'status': 'canceled', 'metadata': {}}}}
    assert post('/api/stripe/webhook/test', new).status_code == 200
    assert post('/api/stripe/webhook/test', old).status_code == 200
    assert user('test_subscription_status') == 'premium', user('test_subscription_status')
    assert user('stripe_subscription_id_test') == 'sub_new', user('stripe_subscription_id_test')
    gone = {'id': 'evt_gone', 'type': 'customer.subscription.deleted',
            'data': {'object': {'id': 'sub_new', 'customer': 'cus_1', 'status': 'canceled', 'metadata': {}}}}
    assert post('/api/stripe/webhook/test', gone).status_code == 200
    assert user('test_subscription_status') == 'free'
    assert user('stripe_subscription_id_test') is None, 'cancel must clear the id, not store the dead one'


TOK = 'a' * 64


def test_checkout_expires_older_open_sessions():
    # #27: a second checkout must kill the first, so both cannot be paid.
    reset()
    patch('STRIPE_PRICE_MONTHLY', 'price_m')
    patch('STRIPE_PRICE_YEARLY', 'price_y')
    with db() as c:
        c.execute("INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, 1, ?, ?)",
                  (TOK, api.now_ts(), api.now_ts() + 3600))
    expired = []

    class L:
        def __init__(self, data): self.data = data
    saved = (api.stripe.Subscription.list, api.stripe.checkout.Session.list,
             api.stripe.checkout.Session.expire, api.stripe.checkout.Session.create)
    api.stripe.Subscription.list = lambda **_: L([])
    api.stripe.checkout.Session.list = lambda **kw: L([{'id': 'cs_old'}] if kw.get('status') == 'open' else [])
    api.stripe.checkout.Session.expire = lambda sid, **_: expired.append(sid)
    api.stripe.checkout.Session.create = lambda **_: type('S', (), {'url': 'https://x', 'id': 'cs_new'})()
    try:
        r = client.post('/api/billing/checkout', json={'plan': 'monthly'},
                        headers={'Authorization': 'Bearer ' + TOK})
    finally:
        (api.stripe.Subscription.list, api.stripe.checkout.Session.list,
         api.stripe.checkout.Session.expire, api.stripe.checkout.Session.create) = saved
    assert r.status_code == 200, r.get_json()
    assert expired == ['cs_old'], expired



def test_checkout_stops_if_account_deleted_while_customer_made():
    # Deletion commits while Stripe makes the customer: no checkout may open.
    reset()
    patch('STRIPE_PRICE_MONTHLY', 'price_m')
    patch('STRIPE_PRICE_YEARLY', 'price_y')
    with db() as c:
        c.execute("UPDATE users SET stripe_customer_id = NULL WHERE id = 1")
        c.execute("INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, 1, ?, ?)",
                  ('b' * 64, api.now_ts(), api.now_ts() + 3600))
    created = []

    def make_customer(**_):
        with db() as c:
            c.execute("DELETE FROM users WHERE id = 1")
        return type('C', (), {'id': 'cus_late'})()
    saved = (api.stripe.Customer.create, api.stripe.checkout.Session.create)
    api.stripe.Customer.create = make_customer
    api.stripe.checkout.Session.create = lambda **kw: created.append(kw)
    try:
        r = client.post('/api/billing/checkout', json={'plan': 'monthly'},
                        headers={'Authorization': 'Bearer ' + 'b' * 64})
    finally:
        api.stripe.Customer.create, api.stripe.checkout.Session.create = saved
    assert r.status_code == 401, r.status_code
    assert created == [], 'checkout opened for a deleted account'



def test_two_first_checkouts_share_one_customer():
    # Two first checkouts at once: the second must reuse the customer the first
    # stored, not overwrite it, or deletion's sweep misses the first one's sub.
    reset()
    patch('STRIPE_PRICE_MONTHLY', 'price_m')
    patch('STRIPE_PRICE_YEARLY', 'price_y')
    tok = 'c' * 64
    with db() as c:
        c.execute("UPDATE users SET stripe_customer_id = NULL WHERE id = 1")
        c.execute("INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, 1, ?, ?)",
                  (tok, api.now_ts(), api.now_ts() + 3600))
    created = []

    class L:
        def __init__(self, data): self.data = data

    def make_customer(**_):
        with db() as c:
            c.execute("UPDATE users SET stripe_customer_id = 'cus_first' WHERE id = 1")
        return type('C', (), {'id': 'cus_second'})()
    saved = (api.stripe.Customer.create, api.stripe.checkout.Session.create,
             api.stripe.Subscription.list, api.stripe.checkout.Session.list)
    api.stripe.Customer.create = make_customer
    api.stripe.checkout.Session.create = lambda **kw: (created.append(kw.get('customer')),
                                                      type('S', (), {'url': 'https://x', 'id': 'cs'})())[1]
    api.stripe.Subscription.list = lambda **_: L([])
    api.stripe.checkout.Session.list = lambda **_: L([])
    try:
        r = client.post('/api/billing/checkout', json={'plan': 'monthly'},
                        headers={'Authorization': 'Bearer ' + tok})
    finally:
        (api.stripe.Customer.create, api.stripe.checkout.Session.create,
         api.stripe.Subscription.list, api.stripe.checkout.Session.list) = saved
    assert r.status_code == 200, r.get_json()
    assert created == ['cus_first'], created
    assert user('stripe_customer_id') == 'cus_first'



def test_paid_sub_relinks_user_to_its_customer():
    # A user split across two customers before 70f4880: the customer that
    # actually pays is the one account deletion must sweep.
    reset()
    paid = {'id': 'sub_paid', 'customer': 'cus_paying', 'status': 'active',
            'current_period_end': 4_000_000_000, 'metadata': {'user_id': '1', 'app': 'myglpshot'}}
    api.stripe.Subscription.retrieve = lambda sid, **_: paid
    try:
        post('/api/stripe/webhook', {'id': 'evt_relink', 'type': 'customer.subscription.created',
                                     'data': {'object': {'id': 'sub_paid', 'customer': 'cus_paying'}}})
    finally:
        api.stripe.Subscription.retrieve = fake_retrieve
    assert user('stripe_customer_id') == 'cus_paying', user('stripe_customer_id')



def test_deletion_mid_relink_still_cancels():
    # Deletion commits after the webhook found the user by metadata but before
    # it relinked: the webhook must see the row gone and cancel the sub.
    reset()
    deleted = []
    paid = {'id': 'sub_mid', 'customer': 'cus_paying', 'status': 'active',
            'current_period_end': 4_000_000_000, 'metadata': {'user_id': '1', 'app': 'myglpshot'}}
    real_connect = sqlite3.connect

    def racing_connect(*a, **kw):
        conn = real_connect(*a, **kw)

        def on_stmt(sql):
            if sql.startswith('UPDATE users SET stripe_customer_id'):
                with real_connect(os.environ['MGS_DB']) as c:
                    c.execute('DELETE FROM users WHERE id = 1')
        conn.set_trace_callback(on_stmt)
        return conn
    saved_delete = api.stripe.Subscription.delete
    api.stripe.Subscription.retrieve = lambda sid, **_: paid
    api.stripe.Subscription.delete = lambda sid, **kw: deleted.append(sid)
    sqlite3.connect = racing_connect
    try:
        r = post('/api/stripe/webhook', {'id': 'evt_mid', 'type': 'customer.subscription.created',
                                         'data': {'object': {'id': 'sub_mid', 'customer': 'cus_paying'}}})
    finally:
        sqlite3.connect = real_connect
        api.stripe.Subscription.retrieve = fake_retrieve
        api.stripe.Subscription.delete = saved_delete
    assert r.status_code == 200, r.status_code
    assert deleted == ['sub_mid'], deleted



def test_dead_sub_event_does_not_relink():
    reset()
    dead = {'id': 'sub_dead_old', 'customer': 'cus_old', 'status': 'canceled',
            'current_period_end': 1, 'metadata': {'user_id': '1', 'app': 'myglpshot'}}
    api.stripe.Subscription.retrieve = lambda sid, **_: dead
    try:
        post('/api/stripe/webhook', {'id': 'evt_dead_old', 'type': 'customer.subscription.deleted',
                                     'data': {'object': {'id': 'sub_dead_old', 'customer': 'cus_old'}}})
    finally:
        api.stripe.Subscription.retrieve = fake_retrieve
    assert user('stripe_customer_id') == 'cus_1', user('stripe_customer_id')


def retrieved(**sub):
    api.stripe.Subscription.retrieve = lambda sid, **_: dict(
        {'id': sid, 'customer': 'cus_1', 'metadata': {}}, **sub)
    try:
        r = post('/api/stripe/webhook', {'id': f'evt_{len(event_rows())}', 'type': 'customer.subscription.updated',
                                         'data': {'object': {'id': 'sub_1', 'customer': 'cus_1'}}})
        assert r.status_code == 200, r.get_json()
    finally:
        api.stripe.Subscription.retrieve = fake_retrieve


DAY = 86400


def test_failed_renewal_gets_seven_days_only():
    reset()
    start = int(time.time()) - 2 * DAY
    end = start + 365 * DAY
    # Stripe moves the period on before it charges the card.
    retrieved(status='active', current_period_start=start, current_period_end=end)
    assert user('premium_until') == end
    for _ in range(2):  # safe to replay
        retrieved(status='past_due', current_period_start=start, current_period_end=end)
        assert user('premium_until') == start + 7 * DAY, user('premium_until') - start
        assert user('subscription_status') == 'premium'
    # The card goes through late: the whole period is theirs again.
    retrieved(status='active', current_period_start=start, current_period_end=end)
    assert user('premium_until') == end


def test_grace_applies_when_the_renewal_event_was_missed():
    reset()
    start = int(time.time()) - 2 * DAY
    retrieved(status='active', current_period_start=start - 30 * DAY, current_period_end=start)
    retrieved(status='past_due', current_period_start=start, current_period_end=start + 30 * DAY)
    assert user('premium_until') == start + 7 * DAY


def test_unpaid_after_grace_is_free():
    reset()
    start = int(time.time()) - 10 * DAY
    retrieved(status='active', current_period_start=start, current_period_end=start + 365 * DAY)
    retrieved(status='unpaid', current_period_start=start, current_period_end=start + 365 * DAY)
    assert user('subscription_status') == 'free', user('subscription_status')
    assert user('premium_until') == start + 7 * DAY


def test_a_later_unpaid_period_gives_no_new_grace():
    reset()
    first = int(time.time()) - 31 * DAY
    retrieved(status='active', current_period_start=first, current_period_end=first + 30 * DAY)
    retrieved(status='past_due', current_period_start=first, current_period_end=first + 30 * DAY)
    retrieved(status='past_due', current_period_start=first + 30 * DAY, current_period_end=first + 60 * DAY)
    assert user('premium_until') == first + 7 * DAY, user('premium_until') - first


failed = 0
def failed_payment(days_ago):
    """A yearly sub whose current period started `days_ago` and was extended before the charge."""
    reset()
    start = int(time.time()) - days_ago * DAY
    period = {'current_period_start': start, 'current_period_end': start + 365 * DAY}
    retrieved(status='active', **period)
    return start, period


def test_cancel_for_non_payment_keeps_only_the_grace():
    for days_ago, status in ((2, 'premium'), (10, 'free')):
        start, period = failed_payment(days_ago)
        for _ in range(2):
            retrieved(status='canceled', cancellation_details={'reason': 'payment_failed'}, **period)
            assert user('premium_until') == start + 7 * DAY, user('premium_until') - start
            assert user('subscription_status') == status, (days_ago, user('subscription_status'))


def test_cancel_by_the_user_keeps_the_paid_period():
    start, period = failed_payment(2)
    retrieved(status='canceled', cancellation_details={'reason': 'cancellation_requested'}, **period)
    assert user('premium_until') == start + 365 * DAY


def test_failed_plan_change_keeps_time_already_paid():
    # Monthly with 20 days left, switched to yearly, and the charge failed.
    reset()
    now = int(time.time())
    retrieved(status='active', current_period_start=now - 10 * DAY, current_period_end=now + 20 * DAY)
    retrieved(status='past_due', current_period_start=now, current_period_end=now + 365 * DAY,
              latest_invoice={'billing_reason': 'subscription_update'})
    assert user('premium_until') == now + 20 * DAY, user('premium_until') - now


def test_a_failed_plan_change_that_left_the_dates_alone_cuts_nothing():
    reset()
    now = int(time.time())
    period = {'current_period_start': now - 165 * DAY, 'current_period_end': now + 200 * DAY}
    retrieved(status='active', **period)
    retrieved(status='past_due', latest_invoice={'status': 'open', 'billing_reason': 'subscription_update'}, **period)
    assert user('premium_until') == now + 200 * DAY, user('premium_until') - now


def test_cancel_with_an_unpaid_plan_change_keeps_the_paid_year():
    for invoice in ('open', 'void'):
        reset()
        now = int(time.time())
        period = {'current_period_start': now - 165 * DAY, 'current_period_end': now + 200 * DAY}
        retrieved(status='active', **period)
        retrieved(status='canceled', cancellation_details={'reason': 'cancellation_requested'},
                  latest_invoice={'status': invoice, 'billing_reason': 'subscription_update'}, **period)
        assert user('premium_until') == now + 200 * DAY, (invoice, user('premium_until') - now)
        assert user('subscription_status') == 'premium'


def test_another_subs_failure_leaves_prepaid_time_alone():
    # The current sub was cancelled by the user (paid through next year); an old one then goes unpaid.
    start, period = failed_payment(2)
    retrieved(status='canceled', cancellation_details={'reason': 'cancellation_requested'}, **period)
    old = {'current_period_start': start - 100 * DAY, 'current_period_end': start - 70 * DAY}
    retrieved(id='sub_old', status='unpaid', **old)
    retrieved(id='sub_old', status='canceled', cancellation_details={'reason': 'payment_failed'}, **old)
    assert user('premium_until') == start + 365 * DAY, user('premium_until') - start


def test_failed_plan_change_after_prepaid_time_is_left_alone():
    # The stored date was not written from the unpaid period, so it is money already paid.
    reset()
    now = int(time.time())
    retrieved(status='active', current_period_start=now - 165 * DAY, current_period_end=now + 200 * DAY)
    retrieved(status='past_due', current_period_start=now, current_period_end=now + 365 * DAY,
              latest_invoice={'billing_reason': 'subscription_update'})
    assert user('premium_until') == now + 200 * DAY, user('premium_until') - now


def test_cancel_before_the_renewal_is_paid_keeps_only_the_grace():
    for invoice in ('draft', 'open', 'uncollectible', 'void'):
        start, period = failed_payment(2)
        retrieved(status='canceled', cancellation_details={'reason': 'cancellation_requested'},
                  latest_invoice={'status': invoice, 'billing_reason': 'subscription_cycle'}, **period)
        assert user('premium_until') == start + 7 * DAY, (invoice, user('premium_until') - start)


def test_cancel_after_the_renewal_is_paid_keeps_the_period():
    start, period = failed_payment(2)
    retrieved(status='canceled', cancellation_details={'reason': 'cancellation_requested'},
              latest_invoice={'status': 'paid', 'billing_reason': 'subscription_cycle'}, **period)
    assert user('premium_until') == start + 365 * DAY, user('premium_until') - start


def test_a_busy_lock_fails_fast_so_stripe_retries():
    start, period = failed_payment(2)
    api.stripe.Subscription.retrieve = lambda sid, **_: dict(
        period, id=sid, customer='cus_1', metadata={}, status='past_due')
    replies = []

    def deliver():
        replies.append(post('/api/stripe/webhook', {
            'id': 'evt_busy', 'type': 'customer.subscription.updated',
            'data': {'object': {'id': 'sub_1', 'customer': 'cus_1'}}}))

    rows = len(event_rows())
    try:
        with open(api.DB_PATH + '.stripe-lock', 'w') as holder:
            fcntl.flock(holder, fcntl.LOCK_EX)
            waiting = threading.Thread(target=deliver)
            waiting.start()
            waiting.join(8)
            stuck = waiting.is_alive()
        waiting.join()
        assert not stuck, 'webhook waited for the lock with no limit'
        assert replies[0].status_code == 500, replies[0].get_json()
        assert len(event_rows()) == rows
        deliver()
        assert replies[1].status_code == 200, replies[1].get_json()
        assert user('premium_until') == start + 7 * DAY
    finally:
        api.stripe.Subscription.retrieve = fake_retrieve


def test_a_slow_delivery_cannot_apply_after_a_newer_one():
    # One delivery reads past_due and stalls; the retry succeeds and a second delivery arrives.
    start, period = failed_payment(2)
    stripe_state = {'status': 'past_due'}
    fetched, errors = threading.Event(), []

    def slow_then_fast(sid, **_):
        seen = dict(period, id=sid, customer='cus_1', metadata={}, status=stripe_state['status'])
        if not fetched.is_set():
            fetched.set()
            time.sleep(0.5)
        return seen

    def deliver(eid):
        r = post('/api/stripe/webhook', {'id': eid, 'type': 'customer.subscription.updated',
                                         'data': {'object': {'id': 'sub_1', 'customer': 'cus_1'}}})
        if r.status_code != 200:
            errors.append(r.get_json())

    api.stripe.Subscription.retrieve = slow_then_fast
    try:
        first = threading.Thread(target=deliver, args=('evt_slow',))
        first.start()
        assert fetched.wait(5)
        stripe_state['status'] = 'active'
        deliver('evt_fast')
        first.join()
    finally:
        api.stripe.Subscription.retrieve = fake_retrieve
    assert not errors, errors
    assert user('premium_until') == start + 365 * DAY, user('premium_until') - start


def test_sub_of_deleted_account_is_cancelled():
    reset()
    deleted = []
    api.stripe.Subscription.delete = lambda sid, **kw: deleted.append((sid, kw.get('api_key')))
    orphan = {'id': 'sub_orphan', 'customer': 'cus_gone', 'status': 'active',
              'current_period_end': 4_000_000_000, 'metadata': {'user_id': '999', 'app': 'myglpshot'}}
    api.stripe.Subscription.retrieve = lambda sid, **_: orphan
    try:
        r = post('/api/stripe/webhook', {'id': 'evt_orphan', 'type': 'checkout.session.completed',
                                         'data': {'object': {'customer': 'cus_gone', 'subscription': 'sub_orphan',
                                                             'metadata': {'user_id': '999'}}}})
        assert r.status_code == 200, r.get_json()
        assert deleted == [('sub_orphan', api.STRIPE_API_KEY)], deleted
        # A sub another app made on the same Stripe account is never touched.
        deleted.clear()
        orphan['metadata'] = {'user_id': '999'}
        orphan['id'] = 'sub_other_app'
        post('/api/stripe/webhook', {'id': 'evt_other', 'type': 'customer.subscription.created',
                                     'data': {'object': {'id': 'sub_other_app', 'customer': 'cus_gone'}}})
        assert deleted == [], deleted
    finally:
        api.stripe.Subscription.retrieve = fake_retrieve


for name, fn in list(globals().items()):
    if name.startswith('test_') and callable(fn):
        try:
            fn()
            print(f'ok   {name}')
        except AssertionError as e:
            failed += 1
            print(f'FAIL {name}: {e}')
print(f'{"FAILED" if failed else "PASSED"} ({failed} failing)')
sys.exit(1 if failed else 0)
