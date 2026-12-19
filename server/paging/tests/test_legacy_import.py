"""Tests for contract C5: legacy database import."""

import io
import json
import os
import sqlite3
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase

from accounts.models import ApiKey, User
from paging import settings_store
from paging.legacy_import import LegacyImportError, run_import
from paging.models import Capcode, Message

SEED_SQL = Path(__file__).parent / 'data' / 'legacy_seed.sql'
BCRYPTJS_HASH = ('$2a$08$i/QSZEOaauLaXopoDnT1huV.yWUk1Zs6e3gMRfqXOoq9Nv8J'
                 'hdqhi')  # 'correct horse battery'


class LegacyDbMixin(object):

    def make_legacy_db(self, extra_sql=''):
        handle, path = tempfile.mkstemp(suffix='.db')
        os.close(handle)
        self.addCleanup(os.remove, path)
        conn = sqlite3.connect(path)
        conn.executescript(SEED_SQL.read_text(encoding='utf-8'))
        if extra_sql:
            conn.executescript(extra_sql)
        conn.commit()
        conn.close()
        return path

    def make_config(self, config):
        handle, path = tempfile.mkstemp(suffix='.json')
        with os.fdopen(handle, 'w') as out:
            json.dump(config, out)
        self.addCleanup(os.remove, path)
        return path


class SeedImportTests(LegacyDbMixin, TestCase):

    def test_seed_rows_and_ids_are_kept(self):
        path = self.make_legacy_db()
        before = os.path.getmtime(path)
        report = run_import(path)
        self.assertEqual(report.counts['messages'], 5)
        self.assertEqual(report.counts['capcodes'], 4)
        self.assertEqual(report.counts['users'], 3)
        rows = Message.objects.order_by('id').values_list(
            'id', 'address', 'timestamp')
        self.assertEqual(
            list(rows),
            [(1, '1234567', 1529487722), (2, '1234567', 1529488007),
             (3, '1234568', 1529489509), (4, '1234569', 1529495672),
             (5, '1234570', 1529494321)])
        ignored = Capcode.objects.get(id=4)
        self.assertTrue(ignored.ignore)
        self.assertEqual(Capcode.objects.get(id=1).pluginconf, {})
        self.assertEqual(os.path.getmtime(path), before)

    def test_users_map_and_disabled_user(self):
        run_import(self.make_legacy_db())
        admin = User.objects.get(username='adminactive')
        self.assertEqual((admin.role, admin.is_active, admin.first_name,
                          admin.last_name), ('admin', True, 'Active',
                                             'Admin'))
        self.assertFalse(User.objects.get(username='admindisabled').is_active)
        self.assertTrue(admin.password.startswith('bcrypt$$2a$08$'))

    def test_new_rows_continue_after_imported_ids(self):
        run_import(self.make_legacy_db())
        msg = Message.objects.create(address='1', message='m', source='s')
        self.assertEqual(msg.id, 6)
        cap = Capcode.objects.create(address='1', alias='a')
        self.assertEqual(cap.id, 5)

    def test_search_index_is_filled(self):
        run_import(self.make_legacy_db())
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM messages_search "
                           "WHERE messages_search MATCH 'Test'")
            self.assertEqual(cursor.fetchone()[0], 5)

    def test_target_must_be_empty(self):
        path = self.make_legacy_db()
        run_import(path)
        with self.assertRaises(LegacyImportError):
            run_import(path)
        self.assertEqual(Message.objects.count(), 5)


class EdgeCaseImportTests(LegacyDbMixin, TestCase):
    """Bad data that legacy code can write."""

    EXTRA = """
    UPDATE capcodes SET pluginconf = '{"Pushover": {"enable": true},
        "Twitter": {"enable": true}}' WHERE id = 1;
    UPDATE capcodes SET pluginconf = 'not json' WHERE id = 2;
    UPDATE capcodes SET pluginconf = 'null', ignore = '1' WHERE id = 3;
    UPDATE messages SET alias_id = 1 WHERE id IN (1, 2);
    UPDATE messages SET alias_id = 99 WHERE id = 3;
    UPDATE messages SET timestamp = 'garbage' WHERE id = 4;
    UPDATE users SET lastlogondate = '2020-05-10 21:30:00' WHERE id = 2;
    UPDATE users SET lastlogondate = '1589146200000' WHERE id = 3;
    UPDATE users SET password = '%s' WHERE id = 2;
    UPDATE users SET password = 'plaintext?' WHERE id = 4;
    """ % BCRYPTJS_HASH

    def setUp(self):
        self.report = run_import(self.make_legacy_db(self.EXTRA))

    def test_pluginconf(self):
        self.assertEqual(Capcode.objects.get(id=1).pluginconf,
                         {'Pushover': {'enable': True}})
        self.assertEqual(Capcode.objects.get(id=2).pluginconf, {})
        self.assertEqual(Capcode.objects.get(id=3).pluginconf, {})
        self.assertTrue(Capcode.objects.get(id=3).ignore)
        self.assertEqual(self.report.counts['capcodes.bad_pluginconf'], 1)
        self.assertEqual(self.report.counts['capcodes.removed_plugin_conf'],
                         1)

    def test_orphan_alias_and_bad_timestamp(self):
        self.assertEqual(Message.objects.get(id=1).alias_id, 1)
        self.assertIsNone(Message.objects.get(id=3).alias_id)
        self.assertIsNone(Message.objects.get(id=4).timestamp)
        self.assertEqual(self.report.counts['messages.orphan_alias_cleared'],
                         1)
        self.assertEqual(self.report.counts['messages.bad_timestamp_cleared'],
                         1)

    def test_both_lastlogon_formats(self):
        text_user = User.objects.get(id=2)
        ms_user = User.objects.get(id=3)
        self.assertEqual(text_user.last_login.isoformat(),
                         '2020-05-10T21:30:00+00:00')
        self.assertEqual(ms_user.last_login.isoformat(),
                         '2020-05-10T21:30:00+00:00')

    def test_passwords(self):
        user = User.objects.get(id=2)
        self.assertTrue(user.check_password('correct horse battery'))
        broken = User.objects.get(id=4)
        self.assertFalse(broken.has_usable_password())
        self.assertTrue(any('must reset' in w for w in self.report.warnings))


class ConfigImportTests(LegacyDbMixin, TestCase):

    def test_settings_keys_and_plugins(self):
        config = {
            'global': {'monitorName': 'Brigade Pager',
                       'sessionSecret': 'never-imported'},
            'database': {'type': 'sqlite3', 'file': './messages.db'},
            'messages': {'pdwMode': 'true', 'defaultLimit': '50',
                         'maxLimit': 'lots', 'HideCapcode': True},
            'auth': {'registration': False, 'keys': [
                {'name': 'example1',
                 'key': 'reallylongkeythatneedstobechanged'},
                {'name': 'reader', 'key': 'a-real-legacy-key-1234567890'},
                {'name': 'reader-dup', 'key': 'a-real-legacy-key-1234567890'},
                {'name': 'blank', 'key': '  '},
            ]},
            'plugins': {'Pushover': {'enable': True, 'pushAPIKEY': 'x'},
                        'Twitter': {'enable': True}},
        }
        report = run_import(self.make_legacy_db(),
                            self.make_config(config))
        self.assertEqual(settings_store.get('global.monitorName'),
                         'Brigade Pager')
        self.assertIs(settings_store.get('messages.pdwMode'), True)
        self.assertEqual(settings_store.get('messages.defaultLimit'), 50)
        self.assertEqual(settings_store.get('messages.maxLimit'), 120)
        self.assertIs(settings_store.get('messages.HideCapcode'), True)
        self.assertEqual(settings_store.get('plugins'),
                         {'Pushover': {'enable': True, 'pushAPIKEY': 'x'}})
        self.assertEqual(ApiKey.objects.count(), 1)
        key = ApiKey.objects.authenticate('a-real-legacy-key-1234567890')
        self.assertEqual((key.name, key.scope), ('reader', 'admin'))
        self.assertIsNone(ApiKey.objects.authenticate(
            'reallylongkeythatneedstobechanged'))
        warnings = ' '.join(report.warnings)
        self.assertIn('maxLimit', warnings)
        self.assertIn('Twitter', warnings)
        self.assertIn('example key', warnings)

    def test_unknown_plugin_keys_are_reported(self):
        # Legacy runs any plugins/<key>.js, so a hand-made copy such as
        # Telegram2.js has its own key. This version cannot run it.
        config = {'plugins': {'Telegram': {'enable': True},
                              'Telegram2': {'enable': True, 'x': 1}}}
        report = run_import(self.make_legacy_db(
            "UPDATE capcodes SET pluginconf = "
            "'{\"Telegram2\": {\"enable\": true}}' WHERE id = 1;"),
            self.make_config(config))
        self.assertEqual(settings_store.get('plugins')['Telegram2'],
                         {'enable': True, 'x': 1})
        self.assertTrue(any('Telegram2 is not known' in w
                            for w in report.warnings))
        self.assertFalse(any('plugin Telegram is' in w
                             for w in report.warnings))
        self.assertEqual(report.counts['capcodes.unknown_plugin_conf'], 1)

    def test_failure_rolls_back_everything(self):
        path = self.make_config({'auth': {'keys': [
            {'name': 'x' * 300, 'key': 'k' * 40}]}})
        # Force a failure after rows are written: a key that is already
        # stored violates the unique hash.
        original = ApiKey.objects.add_existing_key

        def failing(*args, **kwargs):
            original(*args, **kwargs)
            return original(*args, **kwargs)
        ApiKey.objects.add_existing_key = failing
        try:
            with self.assertRaises(Exception):
                run_import(self.make_legacy_db(), path)
        finally:
            ApiKey.objects.add_existing_key = original
        self.assertEqual(Message.objects.count(), 0)
        self.assertEqual(Capcode.objects.count(), 0)
        self.assertEqual(User.objects.count(), 0)


class CommandTests(LegacyDbMixin, TestCase):

    def test_import_command_output(self):
        out = io.StringIO()
        call_command('import_legacy', '--db', self.make_legacy_db(),
                     stdout=out)
        self.assertIn('Import complete.', out.getvalue())
        self.assertIn('messages', out.getvalue())

    def test_import_command_rejects_non_pagermon_db(self):
        handle, path = tempfile.mkstemp(suffix='.db')
        os.close(handle)
        self.addCleanup(os.remove, path)
        sqlite3.connect(path).execute('CREATE TABLE other (id int)')
        with self.assertRaises(CommandError):
            call_command('import_legacy', '--db', path, stdout=io.StringIO())

    def test_import_command_missing_file(self):
        with self.assertRaises(CommandError):
            call_command('import_legacy', '--db', '/nonexistent/x.db',
                         stdout=io.StringIO())

    def test_create_apikey_prints_once(self):
        out = io.StringIO()
        call_command('create_apikey', 'reader', stdout=out)
        raw = out.getvalue().strip()
        key = ApiKey.objects.authenticate(raw)
        self.assertEqual(key.scope, 'ingest')
        self.assertNotIn(raw, key.key_hash)
