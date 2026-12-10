#!/usr/bin/env python3
"""Offline selftest for api/crashreport.py (agent-infra#615): off without a DSN,
and nothing that could hold health data or a credential survives the scrubber.
Fake SDK, no network, no sentry_sdk needed:

    python3 scripts/api-crashreport-selftest.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'api'))
import crashreport  # noqa: E402


class FakeSDK:
    def __init__(self):
        self.kw = None

    def init(self, **kw):
        self.kw = kw


# No DSN: disabled, and the SDK is never touched.
sdk = FakeSDK()
r = crashreport.init(dsn='', sdk=sdk)
assert r['enabled'] is False and 'no GLITCHTIP_DSN' in r['reason'], r
assert sdk.kw is None
os.environ.pop('GLITCHTIP_DSN', None)
assert crashreport.init()['enabled'] is False

# Missing sentry_sdk degrades instead of raising.
real_import = crashreport._import_sdk
crashreport._import_sdk = lambda: (None, 'sentry_sdk not installed (X)')
r = crashreport.init(dsn='https://k@example/1')
assert r['enabled'] is False and 'not installed' in r['reason'], r
crashreport._import_sdk = real_import

# A DSN: errors only, privacy options on, scrubber wired, DSN never in status().
sdk = FakeSDK()
assert crashreport.init(dsn='https://secretkey@example/1', sdk=sdk)['enabled'] is True
assert sdk.kw['traces_sample_rate'] == 0.0
assert sdk.kw['trace_propagation_targets'] == []
assert sdk.kw['send_default_pii'] is False
assert sdk.kw['include_local_variables'] is False
assert sdk.kw['max_request_body_size'] == 'never'
assert sdk.kw['before_send'] is crashreport._scrub
assert 'secretkey' not in crashreport.status()

# Scrubber strips cookies, query, body, secret headers, share tokens and breadcrumbs.
event = {
    'request': {
        'url': 'https://app.myglpshot.com/api/share/sharetok123',
        'query_string': 'x=dose',
        'cookies': {'mgs_session': 'sess123'},
        'data': {'weight': 'bodydata123'},
        'headers': {'Authorization': 'Bearer auth123', 'Cookie': 'mgs_session=sess123',
                    'X-Admin-Token': 'admin123', 'Accept': '*/*'},
    },
    'logentry': {'message': 'GET /api/sync/lookup123/exists failed'},
    'breadcrumbs': {'values': [{'message': 'LLM malformed: semaglutide 0.5mg',
                                'data': {'text': 'bodydata123'}}]},
}
out = crashreport._scrub(event)
blob = json.dumps(out)
for secret in ('sharetok123', 'sess123', 'bodydata123', 'auth123', 'admin123',
               'lookup123', 'semaglutide', 'x=dose'):
    assert secret not in blob, secret
assert out['request']['headers']['Accept'] == '*/*'
assert out['request']['headers']['Authorization'] == '[Filtered]'
assert out['request']['url'] == 'https://app.myglpshot.com/api/share/<token>'

# A scrub that fails drops the event instead of sending it raw.
assert crashreport._scrub({'request': 'not a dict'}) is None

# Wired at startup.
with open(os.path.join(crashreport.__file__.rsplit(os.sep, 1)[0], 'app.py'), encoding='utf-8') as f:
    src = f.read()
assert 'crashreport.init()' in src and src.index('crashreport.init()') < src.index('\ninit_db()')

print('api-crashreport-selftest: ok')
