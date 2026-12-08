"""Adapter that runs the new Django server for contract tests.

The start state equals the legacy adapter's: the legacy knex seed
(server/paging/tests/data/legacy_seed.sql) is loaded with
`manage.py import_legacy`, which also tests contract C5 on each run.

A template database is built once per run. Each reset() copies it into
a new data directory and starts a new server process.
"""

import http.cookiejar
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

from contract.adapters.legacy import API_KEY, PASSWORD, USERS

SEED_SQL = os.path.join('paging', 'tests', 'data', 'legacy_seed.sql')

CREATE_USERS = """
import json, os
from accounts.models import User
for spec in json.loads(os.environ['CT_USERS']):
    password = spec.pop('password')
    user = User(username=spec['username'], email=spec['email'],
                first_name=spec['givenname'], last_name=spec['surname'],
                role=spec['role'], is_active=spec['status'] == 'active')
    user.set_password(password)
    user.save()
"""

APPLY_SETTINGS = """
import json, os
from paging import settings_store
for key, value in json.loads(os.environ['CT_SETTINGS']).items():
    settings_store.set_value(key, value)
"""

# Make a session for a user without the login UI, so the contract tests
# do not depend on how login looks. Prints the session key.
MAKE_SESSION = """
import os
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY
from django.contrib.auth import SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore
from accounts.models import User
user = User.objects.get(username=os.environ['CT_USERNAME'])
session = SessionStore()
session[SESSION_KEY] = str(user.pk)
session[BACKEND_SESSION_KEY] = 'django.contrib.auth.backends.ModelBackend'
session[HASH_SESSION_KEY] = user.get_session_auth_hash()
session.create()
print(session.session_key)
"""


class DjangoAdapter(object):

    def __init__(self, server_dir, port=3998, python=None):
        self.dir = os.path.abspath(server_dir)
        if not os.path.isfile(os.path.join(self.dir, 'manage.py')):
            raise SystemExit('No manage.py in %s' % self.dir)
        self.python = python or sys.executable
        self.port = port
        self.base_url = 'http://127.0.0.1:%d' % port
        self.api_key = API_KEY
        self.proc = None
        self.work = tempfile.mkdtemp(prefix='pagermon-django-')
        self.template_db = None
        self.data_dir = None

    # -- lifecycle ---------------------------------------------------------

    def reset(self):
        self.stop()
        if self.template_db is None:
            self._build_template()
        self.data_dir = tempfile.mkdtemp(dir=self.work)
        shutil.copy(self.template_db,
                    os.path.join(self.data_dir, 'pagermon.db'))
        log = open(os.path.join(self.data_dir, 'server.log'), 'ab')
        self.proc = subprocess.Popen(
            [self.python, 'manage.py', 'runserver', '--noreload',
             '127.0.0.1:%d' % self.port],
            cwd=self.dir, env=self._env(self.data_dir), stdout=log,
            stderr=subprocess.STDOUT)
        self._wait_for_port()

    def stop(self):
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc = None

    def cleanup(self):
        self.stop()
        shutil.rmtree(self.work, ignore_errors=True)

    # -- abstract operations used by the runner ------------------------------

    def apply_settings(self, settings):
        if settings:
            self._manage(['shell', '-v', '0', '-c', APPLY_SETTINGS],
                         self.data_dir, CT_SETTINGS=json.dumps(settings))

    def authenticate(self, client, role):
        if role not in USERS:
            return
        out = self._manage(['shell', '-v', '0', '-c', MAKE_SESSION],
                           self.data_dir,
                           CT_USERNAME=USERS[role]['username'])
        session_key = out.strip().splitlines()[-1]
        client.jar.set_cookie(http.cookiejar.Cookie(
            version=0, name='sessionid', value=session_key, port=None,
            port_specified=False, domain='127.0.0.1', domain_specified=False,
            domain_initial_dot=False, path='/', path_specified=True,
            secure=False, expires=None, discard=True, comment=None,
            comment_url=None, rest={'HttpOnly': None}))

    # -- helpers -----------------------------------------------------------

    def _env(self, data_dir, **extra):
        env = dict(os.environ, PAGERMON_DATA_DIR=data_dir,
                   PAGERMON_SECRET_KEY='contract-test-secret-key',
                   PAGERMON_LOG_LEVEL='WARNING', PYTHONUNBUFFERED='1')
        env.update(extra)
        return env

    def _manage(self, args, data_dir, **extra):
        result = subprocess.run([self.python, 'manage.py'] + args,
                                cwd=self.dir, env=self._env(data_dir,
                                                            **extra),
                                stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=120)
        output = result.stdout.decode('utf-8', errors='replace')
        if result.returncode != 0:
            raise RuntimeError('manage.py %s failed:\n%s'
                               % (args[0], output))
        return output

    def _build_template(self):
        data_dir = os.path.join(self.work, 'template')
        os.makedirs(data_dir)
        legacy_db = os.path.join(self.work, 'legacy_seed.db')
        with open(os.path.join(self.dir, SEED_SQL), encoding='utf-8') as fh:
            conn = sqlite3.connect(legacy_db)
            conn.executescript(fh.read())
            conn.commit()
            conn.close()
        self._manage(['migrate', '-v0'], data_dir)
        self._manage(['import_legacy', '--db', legacy_db], data_dir)
        proc = subprocess.run(
            [self.python, 'manage.py', 'create_apikey', 'contract',
             '--scope', 'admin', '--stdin'],
            cwd=self.dir, env=self._env(data_dir),
            input=(API_KEY + '\n').encode(), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=60)
        if proc.returncode != 0:
            raise RuntimeError('create_apikey failed:\n%s'
                               % proc.stdout.decode())
        users = [dict(spec, password=PASSWORD) for spec in USERS.values()]
        self._manage(['shell', '-v', '0', '-c', CREATE_USERS], data_dir,
                     CT_USERS=json.dumps(users))
        self.template_db = os.path.join(data_dir, 'pagermon.db')

    def _wait_for_port(self, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError('django server exited; see %s'
                                   % self.data_dir)
            try:
                with socket.create_connection(('127.0.0.1', self.port), 1):
                    return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError('django server did not open port %d' % self.port)
