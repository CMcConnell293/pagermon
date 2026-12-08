"""Contract test runner for the PagerMon HTTP API.

The runner is server-agnostic. It executes the steps in scenarios.py
against one server adapter and either records the responses (record
mode) or compares them with a stored fixture file (check mode).

Python 3 standard library only.

Usage:
    python3 -m contract.runner record --adapter legacy \
        --legacy-dir /path/to/legacy/server --out contract/fixtures/legacy.json
    python3 -m contract.runner check --adapter legacy \
        --legacy-dir /path/to/legacy/server
    python3 -m contract.runner check --adapter django \
        --server-dir server --python /path/to/venv/bin/python
"""

import argparse
import http.cookiejar
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

from contract import scenarios

FIXTURE_DEFAULT = 'contract/fixtures/legacy.json'
CHANGES_DEFAULT = 'contract/changes.json'


class Response(object):
    """A normalised HTTP response."""

    def __init__(self, status, content_type, text):
        self.status = status
        self.content_type = content_type
        self.text = text

    def as_record(self):
        """Return a JSON-serialisable form for fixtures."""
        record = {'status': self.status, 'type': self.content_type}
        if self.content_type == 'application/json':
            try:
                record['json'] = json.loads(self.text)
                return record
            except ValueError:
                pass
        record['text'] = self.text
        return record


class Client(object):
    """A small HTTP client with its own cookie jar (one session)."""

    def __init__(self, base_url, timeout=15):
        self.base_url = base_url.rstrip('/')
        self.timeout = timeout
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar),
            _NoRedirect())

    def request(self, method, path, headers=None, form=None, json_body=None):
        """Send one request and return a Response. Never raise on 4xx/5xx."""
        url = self.base_url + path
        data = None
        all_headers = {'User-Agent': 'pagermon-contract'}
        if form is not None:
            data = urllib.parse.urlencode(form).encode('utf-8')
            all_headers['Content-Type'] = 'application/x-www-form-urlencoded'
        elif json_body is not None:
            data = json.dumps(json_body).encode('utf-8')
            all_headers['Content-Type'] = 'application/json'
        all_headers.update(headers or {})
        req = urllib.request.Request(url, data=data, method=method,
                                     headers=all_headers)
        try:
            resp = self.opener.open(req, timeout=self.timeout)
        except urllib.error.HTTPError as err:
            resp = err
        body = resp.read().decode('utf-8', errors='replace')
        ctype = (resp.headers.get('Content-Type') or '').split(';')[0]
        return Response(resp.status if hasattr(resp, 'status') else resp.code,
                        ctype.strip(), body)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Return 3xx responses as they are, so redirects are part of a record."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def build_adapter(args):
    """Create the adapter that the command line selects."""
    if args.adapter == 'legacy':
        from contract.adapters.legacy import LegacyAdapter
        return LegacyAdapter(args.legacy_dir, port=args.port)
    if args.adapter == 'django':
        from contract.adapters.django_server import DjangoAdapter
        return DjangoAdapter(args.server_dir, port=args.port,
                             python=args.python)
    raise SystemExit('Unknown adapter: %s' % args.adapter)


def run_scenarios(adapter):
    """Run all groups. Return an ordered dict of step id -> record."""
    results = {}
    for group in scenarios.GROUPS:
        adapter.reset()
        try:
            adapter.apply_settings(group.get('settings', {}))
            clients = {}
            for step in group['steps']:
                role = step.get('as', 'anon')
                client = clients.get(role)
                if client is None:
                    client = Client(adapter.base_url)
                    adapter.authenticate(client, role)
                    clients[role] = client
                headers = {}
                if role == 'apikey':
                    headers['apikey'] = adapter.api_key
                elif role == 'badkey':
                    headers['apikey'] = 'not-a-valid-key'
                resp = client.request(step['method'], step['path'],
                                      headers=headers,
                                      form=step.get('form'),
                                      json_body=step.get('json'))
                if step['id'] in results:
                    raise SystemExit('Duplicate step id: %s' % step['id'])
                results[step['id']] = resp.as_record()
        finally:
            adapter.stop()
    return results


def load_json(path, default=None):
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            return json.load(handle)
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def compare(results, fixtures, changes):
    """Return a list of failure strings. Empty list means pass."""
    failures = []
    for step_id, expected in fixtures.items():
        change = changes.get(step_id)
        if change is not None:
            expected = change['expect']
        actual = results.get(step_id)
        if actual is None:
            failures.append('%s: step not run' % step_id)
            continue
        for key, want in expected.items():
            if actual.get(key) != want:
                failures.append('%s: %s differs\n  want: %r\n  got:  %r'
                                % (step_id, key, want, actual.get(key)))
    for step_id in results:
        if step_id not in fixtures:
            failures.append('%s: no fixture (record it first)' % step_id)
    return failures


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('mode', choices=['record', 'check'])
    parser.add_argument('--adapter', choices=['legacy', 'django'],
                        default='legacy')
    parser.add_argument('--legacy-dir', help='Legacy Node server directory')
    parser.add_argument('--server-dir', default='server',
                        help='Django server directory (django adapter)')
    parser.add_argument('--python', help='Python for the Django server '
                                         '(default: this Python)')
    parser.add_argument('--port', type=int, default=3999)
    parser.add_argument('--out', default=FIXTURE_DEFAULT)
    parser.add_argument('--fixtures', default=FIXTURE_DEFAULT)
    parser.add_argument('--changes', default=CHANGES_DEFAULT)
    args = parser.parse_args(argv)

    adapter = build_adapter(args)
    try:
        results = run_scenarios(adapter)
    finally:
        adapter.cleanup()

    if args.mode == 'record':
        with open(args.out, 'w', encoding='utf-8') as handle:
            json.dump(results, handle, indent=2, sort_keys=False)
            handle.write('\n')
        print('Recorded %d steps to %s' % (len(results), args.out))
        return 0

    # changes.json holds legacy bugs that only a new server fixes.
    changes = {}
    if args.adapter != 'legacy':
        changes = load_json(args.changes, default={})
    failures = compare(results, load_json(args.fixtures), changes)
    for failure in failures:
        print('FAIL ' + failure)
    print('%d steps, %d failures' % (len(results), len(failures)))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
