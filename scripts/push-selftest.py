#!/usr/bin/env python3
"""Verify the Web Push pipeline without a real browser subscription.

Browser delivery itself needs a user to grant notification permission, which
cannot be automated. Everything up to the handoff to the push service can be,
and that is where the bugs live: allow-listing, replace-not-append scheduling,
claim-once dispatch, and pruning of dead endpoints.

Run inside the API container against a throwaway DB:

    docker exec my-glp-shot-api python push-selftest.py
"""
import base64
import http.server
import os
import sqlite3
import sys
import tempfile
import threading
import time
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

PASS, FAIL = [], []


def check(name, cond, detail=''):
    (PASS if cond else FAIL).append(name)
    print(f'{"PASS" if cond else "FAIL"}  {name}' + (f'  — {detail}' if detail and not cond else ''))


def check_limits(client, con, db_path, sub, hdr, push_send):
    # --- supported push services ----------------------------
    keys = sub['keys']
    bad = [
        'https://127.0.0.1:5012/api/health',
        'https://fcm.googleapis.com.evil.example/x',
        'https://evil.example/fcm.googleapis.com',
        'https://fcm.googleapis.com@127.0.0.1/x',
        'https://127.0.0.1\\@fcm.googleapis.com/x',
        'https://fcm.googleapis.com:8443/x',
        'https://notify.windows.com.evil.example/x',
        'https://fcm.googleapi\u017f.com/x',  # non-ASCII hosts
        'https://a.\u212a.push.apple.com/x',
    ]
    codes = [client.post('/api/push/subscribe', json={'endpoint': e, 'keys': keys}, headers=hdr).status_code for e in bad]
    check('endpoints outside the push services are refused', codes == [400] * len(bad), str(codes))
    good = [
        'https://fcm.googleapis.com/wp/x',
        'https://updates.push.services.mozilla.com/wpush/v2/x',
        'https://wns2-by3p.notify.windows.com/w/?token=x',
        'https://web.push.apple.com/x',
    ]
    codes = [client.post('/api/push/subscribe', json={'endpoint': e, 'keys': keys}, headers=hdr).status_code for e in good]
    check('every supported push service is accepted', codes == [200] * len(good), str(codes))

    # --- device limit ---------------------
    # The first device has delivered before; newer ones that never have must not push it out.
    client.post('/api/push/subscribe', json=dict(sub, endpoint=f"{sub['endpoint']}-works"), headers=hdr)
    con.execute("UPDATE push_subscriptions SET last_ok_at = 1 WHERE endpoint LIKE '%-works'")
    con.commit()
    for i in range(15):
        client.post('/api/push/subscribe', json=dict(sub, endpoint=f"{sub['endpoint']}-{i}"), headers=hdr)
    rows = [r[0] for r in con.execute('SELECT endpoint FROM push_subscriptions')]
    check('devices per account are capped at 10', len(rows) == 10, f'rows={len(rows)}')
    check('the newest device is kept', f"{sub['endpoint']}-14" in rows, str(rows))
    check('a device that has delivered is kept', f"{sub['endpoint']}-works" in rows, str(rows))

    # --- each device is committed as it is sent --------------------
    uid = con.execute('SELECT user_id FROM push_subscriptions').fetchone()[0]
    con.execute('UPDATE push_subscriptions SET endpoint = ? WHERE endpoint = ?',
                ('https://127.0.0.1/old-row', f"{sub['endpoint']}-14"))
    con.commit()
    sender = sqlite3.connect(db_path)
    sender.row_factory = sqlite3.Row
    blocked, called = [], []

    def probing_webpush(**kw):
        called.append(kw['subscription_info']['endpoint'])
        probe = sqlite3.connect(db_path, timeout=0.1)
        try:
            probe.execute('BEGIN IMMEDIATE')
            probe.rollback()
        except sqlite3.OperationalError:
            blocked.append(1)
        finally:
            probe.close()
        return True

    with mock.patch.object(push_send, 'webpush', probing_webpush):
        push_send.send_to_user(sender, uid, 't', 'b')
    sender.close()
    check('database stays writable while pushes are sent', len(called) > 1 and not blocked, f'blocked={len(blocked)}')
    check('a stored address outside the push services is never called',
          'https://127.0.0.1/old-row' not in called, str(called))
    left = con.execute("SELECT COUNT(*) FROM push_subscriptions WHERE endpoint = 'https://127.0.0.1/old-row'").fetchone()[0]
    check('and it is removed', left == 0, f'rows={left}')


def check_redirects(push_send):
    """Redirect responses are not followed."""
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b'=').decode()
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            hits.append(self.path)
            self.send_response(307 if self.path == '/push' else 201)
            if self.path == '/push':
                self.send_header('Location', '/elsewhere')
            self.send_header('Content-Length', '0')
            self.end_headers()

        def log_message(self, *_):
            pass

    server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    device = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    vapid = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, 'big')
    row = {'endpoint': f'http://127.0.0.1:{server.server_port}/push', 'p256dh': b64(device), 'auth': b64(os.urandom(16))}
    with mock.patch.object(push_send, 'allowed_endpoint', lambda e: True), \
            mock.patch.object(push_send, 'VAPID_PRIVATE_KEY', b64(vapid)):
        result = push_send._send_one(row, 't', 'b', '/')
    server.shutdown()
    check('a redirect from a push service is not followed', hits == ['/push'], str(hits))
    check('and counts as a failed send, keeping the device', result == (False, False), str(result))


def main():
    tmp = tempfile.mkdtemp()
    db_path = os.path.join(tmp, 'push-test.db')
    os.environ['MGS_DB'] = db_path
    os.environ['VAPID_PUBLIC_KEY'] = 'test-public'
    os.environ['VAPID_PRIVATE_KEY'] = 'test-private'
    os.environ.setdefault('APP_BASE_URL', 'https://app.myglpshot.com')

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, '/app')
    import app as mgs

    client = mgs.app.test_client()
    now = int(time.time())

    # --- an account with a session ---------------------------------------
    r = client.post('/api/signup', json={'email': 'push@example.com', 'authToken': 'a' * 64})
    check('signup for push test', r.status_code == 200, str(r.data[:120]))
    token = r.get_json()['token']
    hdr = {'Authorization': f'Bearer {token}'}

    # --- VAPID key is public ---------------------------------------------
    r = client.get('/api/push/key')
    check('vapid public key served', r.status_code == 200 and r.get_json()['publicKey'] == 'test-public')

    # --- subscribe --------------------------------------------------------
    sub = {'endpoint': 'https://fcm.googleapis.com/fcm/send/abc123', 'keys': {'p256dh': 'k' * 87, 'auth': 'a' * 22}}
    r = client.post('/api/push/subscribe', json=sub, headers=hdr)
    check('subscribe accepted', r.status_code == 200, str(r.data[:120]))
    r = client.post('/api/push/subscribe', json={'endpoint': 'http://insecure', 'keys': {'p256dh': 'x', 'auth': 'y'}}, headers=hdr)
    check('non-https endpoint refused', r.status_code == 400)
    # A fresh client: the main one holds the session cookie set at signup, so
    # reusing it here would prove nothing.
    anon = mgs.app.test_client()
    r = anon.post('/api/push/subscribe', json=sub)
    check('subscribe requires auth', r.status_code == 401, f'{r.status_code}')
    r = anon.put('/api/push/schedule', json={'reminders': []})
    check('schedule requires auth', r.status_code == 401, f'{r.status_code}')
    r = anon.get('/api/push/status')
    check('status requires auth', r.status_code == 401, f'{r.status_code}')

    # Re-subscribing with the same endpoint must update, not duplicate.
    client.post('/api/push/subscribe', json=sub, headers=hdr)
    con = sqlite3.connect(db_path)
    n = con.execute('SELECT COUNT(*) FROM push_subscriptions').fetchone()[0]
    check('re-subscribe does not duplicate the device', n == 1, f'rows={n}')

    # --- scheduling -------------------------------------------------------
    r = client.put('/api/push/schedule', json={'reminders': [
        {'kind': 'shot', 'fireAt': now + 600},
        {'kind': 'daily:weight', 'fireAt': now + 700},
    ]}, headers=hdr)
    check('schedule accepted', r.status_code == 200 and r.get_json()['queued'] == 2, str(r.data[:150]))

    # Unknown kinds have no server-side copy, so they must be dropped.
    r = client.put('/api/push/schedule', json={'reminders': [
        {'kind': 'shot', 'fireAt': now + 600},
        {'kind': 'daily:secret-medication-name', 'fireAt': now + 800},
        {'kind': '<script>alert(1)</script>', 'fireAt': now + 900},
    ]}, headers=hdr)
    check('unknown reminder kinds are dropped', r.get_json()['queued'] == 1, str(r.data[:150]))

    # Replace, not append.
    total = con.execute('SELECT COUNT(*) FROM push_reminders WHERE sent_at IS NULL').fetchone()[0]
    check('schedule replaces rather than appends', total == 1, f'rows={total}')

    # Past and far-future times are refused.
    r = client.put('/api/push/schedule', json={'reminders': [
        {'kind': 'shot', 'fireAt': now - 100},
        {'kind': 'shot', 'fireAt': now + 400 * 86400},
        {'kind': 'shot', 'fireAt': now + 300},
    ]}, headers=hdr)
    check('past and out-of-horizon times refused', r.get_json()['queued'] == 1, str(r.data[:150]))

    r = client.put('/api/push/schedule', json={'reminders': [{'kind': 'shot', 'fireAt': now + i} for i in range(100)]}, headers=hdr)
    check('oversized schedule refused', r.status_code == 400, f'{r.status_code}')

    # Body text must come from the server's list, never from the client.
    client.put('/api/push/schedule', json={'reminders': [{'kind': 'shot', 'fireAt': now + 300, 'title': 'Tirzepatide 7.5mg', 'body': 'leak'}]}, headers=hdr)
    row = con.execute('SELECT title, body FROM push_reminders WHERE sent_at IS NULL').fetchone()
    check('client cannot set notification text', row and 'Tirzepatide' not in row[0] and row[1] != 'leak', str(row))

    # --- status -----------------------------------------------------------
    r = client.get('/api/push/status', headers=hdr)
    j = r.get_json()
    check('status reports device + queue', j['devices'] == 1 and j['queued'] == 1, str(j))

    # --- dispatch ---------------------------------------------------------
    con.execute('UPDATE push_reminders SET fire_at = ? WHERE sent_at IS NULL', (now - 5,))
    con.commit()

    sent_calls = []
    import push_send

    def fake_webpush(**kw):
        sent_calls.append(kw)
        return True

    with mock.patch.object(push_send, 'webpush', fake_webpush):
        import push_dispatch
        push_dispatch.main()
    check('dispatcher delivered the due reminder', len(sent_calls) == 1, f'calls={len(sent_calls)}')

    # Running again must not re-send: the claim is a conditional UPDATE.
    with mock.patch.object(push_send, 'webpush', fake_webpush):
        push_dispatch.main()
    check('second dispatch does not re-send', len(sent_calls) == 1, f'calls={len(sent_calls)}')

    # --- dead endpoint pruning -------------------------------------------
    con.execute('UPDATE push_reminders SET sent_at = NULL, fire_at = ?', (now - 5,))
    con.commit()

    class Resp:
        status_code = 410

    def gone_webpush(**kw):
        raise push_send.WebPushException('gone', response=Resp())

    with mock.patch.object(push_send, 'webpush', gone_webpush):
        push_dispatch.main()
    left = con.execute('SELECT COUNT(*) FROM push_subscriptions').fetchone()[0]
    check('410 from push service prunes the dead device', left == 0, f'rows={left}')

    # --- a transient failure is retried, not dropped ----------------------
    client.post('/api/push/subscribe', json=sub, headers=hdr)
    con.execute('DELETE FROM push_reminders')
    con.commit()
    client.put('/api/push/schedule', json={'reminders': [{'kind': 'shot', 'fireAt': now + 300}]}, headers=hdr)
    con.execute('UPDATE push_reminders SET fire_at = ? WHERE sent_at IS NULL', (now - 5,))
    con.commit()

    class Resp503:
        status_code = 503

    def flaky_webpush(**kw):
        raise push_send.WebPushException('unavailable', response=Resp503())

    with mock.patch.object(push_send, 'webpush', flaky_webpush):
        push_dispatch.main()
    pending = con.execute('SELECT COUNT(*) FROM push_reminders WHERE sent_at IS NULL').fetchone()[0]
    check('503 from push service leaves the reminder queued for retry', pending == 1, f'pending={pending}')
    retry_calls = []
    with mock.patch.object(push_send, 'webpush', lambda **kw: retry_calls.append(kw) or True):
        push_dispatch.main()
    check('next run delivers it', len(retry_calls) == 1, f'calls={len(retry_calls)}')

    # --- turning off one device keeps the other's reminders ---------------
    laptop = dict(sub, endpoint=sub['endpoint'] + '-laptop')
    client.post('/api/push/subscribe', json=laptop, headers=hdr)
    client.put('/api/push/schedule', json={'reminders': [{'kind': 'shot', 'fireAt': now + 900}]}, headers=hdr)
    client.post('/api/push/unsubscribe', json={'endpoint': laptop['endpoint']}, headers=hdr)
    subs = con.execute('SELECT COUNT(*) FROM push_subscriptions').fetchone()[0]
    queued = con.execute('SELECT COUNT(*) FROM push_reminders WHERE sent_at IS NULL').fetchone()[0]
    check('unsubscribing one device keeps the other and the queue', subs == 1 and queued == 1,
          f'subs={subs} queued={queued}')
    client.post('/api/push/unsubscribe', json={}, headers=hdr)

    # --- unsubscribe clears the queue ------------------------------------
    client.post('/api/push/subscribe', json=sub, headers=hdr)
    client.put('/api/push/schedule', json={'reminders': [{'kind': 'shot', 'fireAt': now + 900}]}, headers=hdr)
    client.post('/api/push/unsubscribe', json={}, headers=hdr)
    subs = con.execute('SELECT COUNT(*) FROM push_subscriptions').fetchone()[0]
    queued = con.execute('SELECT COUNT(*) FROM push_reminders WHERE sent_at IS NULL').fetchone()[0]
    check('unsubscribe drops device and queued reminders', subs == 0 and queued == 0, f'subs={subs} queued={queued}')

    check_limits(client, con, db_path, sub, hdr, push_send)
    check_redirects(push_send)

    # --- deleting the account must remove the push data too ---------------
    client.post('/api/push/subscribe', json=sub, headers=hdr)
    client.put('/api/push/schedule', json={'reminders': [{'kind': 'shot', 'fireAt': now + 900}]}, headers=hdr)
    r = client.delete('/api/me', headers=hdr)
    check('account delete succeeds', r.status_code == 200, str(r.data[:120]))
    subs = con.execute('SELECT COUNT(*) FROM push_subscriptions').fetchone()[0]
    rem = con.execute('SELECT COUNT(*) FROM push_reminders').fetchone()[0]
    check('account delete removes push subscriptions', subs == 0, f'rows={subs}')
    check('account delete removes queued reminders', rem == 0, f'rows={rem}')

    con.close()
    print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
    if FAIL:
        print('FAILED: ' + ', '.join(FAIL))
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
