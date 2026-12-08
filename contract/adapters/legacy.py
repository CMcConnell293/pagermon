"""Adapter that runs the legacy Node.js PagerMon server for contract tests.

Each reset() gives a fresh server process with a fresh, seeded SQLite DB
(knex migrations + knex/seeds/test_data.js), a known API key and two
known users. The adapter never touches the legacy source files; it only
writes config/config.json and the test DB files in the legacy directory.
"""

import json
import os
import shutil
import socket
import subprocess
import tempfile
import time

API_KEY = 'contract-test-api-key-0123456789abcdef'
PASSWORD = 'contract-test-password'
USERS = {
    'admin': {'username': 'ct_admin', 'email': 'ct_admin@example.invalid',
              'givenname': 'Contract', 'surname': 'Admin',
              'role': 'admin', 'status': 'active'},
    'user': {'username': 'ct_user', 'email': 'ct_user@example.invalid',
             'givenname': 'Contract', 'surname': 'User',
             'role': 'user', 'status': 'active'},
}
STATE_FILES = ('test/messages.db', 'sessions', 'sessions.db')


class LegacyAdapter(object):

    def __init__(self, legacy_dir, port=3999):
        if not legacy_dir:
            raise SystemExit('--legacy-dir is required for the legacy adapter')
        self.dir = os.path.abspath(legacy_dir)
        if not os.path.isdir(os.path.join(self.dir, 'node_modules')):
            raise SystemExit('No node_modules in %s (run npm install)'
                             % self.dir)
        self.port = port
        self.base_url = 'http://127.0.0.1:%d' % port
        self.api_key = API_KEY
        self.proc = None
        self.log_dir = tempfile.mkdtemp(prefix='pagermon-legacy-')
        self.env = dict(os.environ, NODE_ENV='test', PORT=str(port))

    # -- lifecycle ---------------------------------------------------------

    def reset(self):
        """Stop any server, rebuild the DB and config, start a new server."""
        self.stop()
        self._write_config()
        for rel in STATE_FILES:
            path = os.path.join(self.dir, rel)
            if os.path.exists(path):
                os.remove(path)
        knex = os.path.join(self.dir, 'node_modules', '.bin', 'knex')
        for cmd in (['migrate:latest'], ['seed:run']):
            self._run([knex] + cmd)
        log = open(os.path.join(self.log_dir, 'server.log'), 'ab')
        self.proc = subprocess.Popen(['node', 'app.js'], cwd=self.dir,
                                     env=self.env, stdout=log,
                                     stderr=subprocess.STDOUT)
        self._wait_for_port()
        self._create_users()

    def stop(self):
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc = None

    # -- abstract operations used by the runner ------------------------------

    def apply_settings(self, settings):
        """Set dotted config keys, e.g. {'messages.HideCapcode': True}."""
        if not settings:
            return
        from contract.runner import Client
        client = Client(self.base_url)
        headers = {'apikey': self.api_key}
        resp = client.request('GET', '/admin/settingsData', headers=headers)
        if resp.status != 200:
            raise RuntimeError('settingsData GET failed: %s' % resp.status)
        config = json.loads(resp.text)['settings']
        for dotted, value in settings.items():
            node = config
            parts = dotted.split('.')
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value
        resp = client.request('POST', '/admin/settingsData', headers=headers,
                              json_body=config)
        if resp.status != 200:
            raise RuntimeError('settingsData POST failed: %s' % resp.status)

    def authenticate(self, client, role):
        if role in USERS:
            resp = client.request('POST', '/auth/login', json_body={
                'username': USERS[role]['username'], 'password': PASSWORD})
            if resp.status != 200:
                raise RuntimeError('login as %s failed: %s %s'
                                   % (role, resp.status, resp.text))

    # -- helpers -----------------------------------------------------------

    def _write_config(self):
        with open(os.path.join(self.dir, 'config', 'default.json'),
                  'r', encoding='utf-8') as handle:
            config = json.load(handle)
        config['global']['loglevel'] = 'error'
        config['global']['sessionSecret'] = 'contract-test-session-secret'
        config['auth']['keys'] = [{'name': 'contract', 'key': API_KEY}]
        path = os.path.join(self.dir, 'config', 'config.json')
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(config, handle, indent=2)

    def _run(self, cmd):
        result = subprocess.run(cmd, cwd=self.dir, env=self.env,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=120)
        if result.returncode != 0:
            raise RuntimeError('%s failed:\n%s'
                               % (' '.join(cmd), result.stdout.decode()))

    def _wait_for_port(self, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError('legacy server exited; see %s'
                                   % self.log_dir)
            try:
                with socket.create_connection(('127.0.0.1', self.port), 1):
                    return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError('legacy server did not open port %d' % self.port)

    def _create_users(self):
        from contract.runner import Client
        client = Client(self.base_url)
        for user in USERS.values():
            body = dict(user, password=PASSWORD)
            resp = client.request('POST', '/api/user',
                                  headers={'apikey': self.api_key},
                                  json_body=body)
            if resp.status != 200:
                raise RuntimeError('create user %s failed: %s %s'
                                   % (user['username'], resp.status,
                                      resp.text))

    def cleanup(self):
        """Stop the server and delete the server logs."""
        self.stop()
        shutil.rmtree(self.log_dir, ignore_errors=True)
