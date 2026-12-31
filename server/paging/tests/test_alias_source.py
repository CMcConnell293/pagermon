"""Alias source (D28): feed, download, list checks, store, races."""

import http.server
import json
import threading
import time
from unittest import mock

from django.db import connection
from django.test import Client, SimpleTestCase, TestCase

from accounts.models import ApiKey
from paging import (alias_scheduler, alias_source, ingest, queries,
                    settings_store)
from paging.models import AliasSource, AliasSyncEvent, Capcode, Message

KEYS = {scope: scope + '-key-for-tests-0123456789abcdef'
        for scope in ('ingest', 'aliases', 'admin')}


def row(address, alias='Name', **extra):
    return dict({'address': address, 'alias': alias, 'agency': 'RFS',
                 'icon': 'fire', 'color': 'red'}, **extra)


def body(*rows, **extra):
    return json.dumps(dict({'format': 'pagermon-aliases', 'version': 1,
                            'aliases': list(rows)}, **extra)).encode()


class FeedTests(TestCase):

    def setUp(self):
        for scope, key in KEYS.items():
            ApiKey.objects.add_existing_key(scope, scope, key)
        Capcode.objects.create(
            address='100', alias='A', agency='RFS', ignore=True,
            pluginconf={'Telegram': {'enable': True, 'chat': '-100secret'}})

    def get(self, scope=None, path='/api/aliasFeed', **headers):
        if scope:
            headers['apikey'] = KEYS[scope]
        return Client().get(path, headers=headers)

    def test_who_may_read(self):
        self.assertEqual([self.get(s).status_code for s in
                          (None, 'ingest', 'aliases', 'admin')],
                         [401, 401, 200, 200])

    def test_shared_fields_only(self):
        resp = self.get('aliases')
        self.assertEqual(resp.json()['aliases'],
                         [{'address': '100', 'alias': 'A', 'agency': 'RFS',
                           'icon': None, 'color': None}])
        self.assertNotIn(b'secret', resp.content)

    def test_etag(self):
        etag = self.get('aliases')['ETag']
        resp = self.get('aliases', **{'If-None-Match': etag})
        self.assertEqual((resp.status_code, resp.content), (304, b''))
        Capcode.objects.update(ignore=False)   # Not in the feed.
        self.assertEqual(self.get('aliases')['ETag'], etag)
        Capcode.objects.update(alias='B')
        self.assertEqual(self.get('aliases', **{
            'If-None-Match': etag}).status_code, 200)

    def test_aliases_from_a_source_are_not_published(self):
        Capcode.objects.create(address='200', alias='B', from_source=True)
        self.assertEqual([a['address'] for a in
                          self.get('aliases').json()['aliases']], ['100'])

    def test_doubled_address_is_sent_once(self):
        Capcode.objects.create(address='100', alias='Second')
        data = self.get('aliases').json()['aliases']
        self.assertEqual([a['alias'] for a in data], ['A'])
        alias_source.parse(self.get('aliases').content)

    def test_aliases_key_has_no_other_rights(self):
        headers = {'apikey': KEYS['aliases']}
        for path in ('/api/capcodes', '/api/capcodeExport',
                     '/api/capcodeRefresh', '/api/messages'):
            resp = Client().post(path, {'address': '1', 'message': 'm',
                                        'alias': 'x'}, headers=headers)
            self.assertEqual(resp.status_code, 401, path)
        self.assertEqual(self.get('aliases', '/api/capcodes').status_code,
                         401)
        settings_store.set_value('messages.apiSecurity', True)
        self.assertEqual(self.get('aliases', '/api/messages').status_code,
                         401)

    def test_aliases_key_does_not_see_hidden_capcodes(self):
        ingest.ingest({'address': '999', 'message': 'm'})
        settings_store.set_value('messages.HideCapcode', True)
        item = self.get('aliases', '/api/messages').json()['messages'][0]
        self.assertNotIn('address', item)


class ParseTests(SimpleTestCase):

    def refused(self, data, text):
        with self.assertRaisesRegex(alias_source.SyncError, text):
            alias_source.parse(data)

    def test_bad_lists_are_refused(self):
        self.refused(b'', 'JSON')
        self.refused(b'<html>login</html>', 'JSON')
        self.refused(b'\xff\xfe', 'JSON')
        self.refused(b'[' * 200000, 'JSON')
        self.refused(body(row('1'))[:-20], 'JSON')
        self.refused(b'[]', 'not an alias list')
        self.refused(b'{"aliases": []}', 'not an alias list')
        self.refused(body(row('1'), version=2), 'version')
        self.refused(body(row('1'), aliases={'a': 1}), 'not an alias list')
        self.refused(body(), 'empty list')
        self.refused(body(row('1'), row('1')), 'two times')
        self.refused(body(row('1'), row(' 1 ')), 'two times')
        for bad in ('', '  ', None, 5, 'x' * 256, '1\x002'):
            self.refused(body(row(bad)), 'bad address')
        self.refused(body('text'), 'bad address')
        with mock.patch.object(alias_source, 'MAX_ALIASES', 1):
            self.refused(body(row('1'), row('2')), 'more than 1')

    def test_bad_names_are_skipped(self):
        good, skipped = alias_source.parse(body(
            row('1'), row('2', ''), row('3', 5), row('4', 'x' * 1001),
            row('5', '\ud800')))
        self.assertEqual((set(good), skipped),
                         ({'1'}, {'2', '3', '4', '5'}))
        self.refused(body(row('1', '')), 'no alias')

    def test_bad_icon_and_colour_get_defaults(self):
        for bad in ('"><script>', 5, None, 'fa fire', 'x\n'):
            good, _ = alias_source.parse(body(row('1', icon=bad, color=bad)))
            self.assertEqual((good['1']['icon'], good['1']['color']),
                             ('question', 'black'), bad)

    def test_control_characters_leave_the_name(self):
        good, _ = alias_source.parse(body(row('1', 'a\nb\x00c')))
        self.assertEqual(good['1']['alias'], 'a b c')


class StoreCase(TestCase):

    def setUp(self):
        self.source = AliasSource.objects.create(
            pk=1, url='http://source.test', apikey='k')

    def sync(self, *rows):
        """One run with this list as the answer of the source."""
        with mock.patch.object(alias_source, 'fetch',
                               return_value=(body(*rows), '"e"')):
            return alias_source.run(force=True)

    def state(self, address):
        cap = Capcode.objects.get(address=address)
        return cap.alias, cap.from_source, cap.source_data is not None

    def actions(self):
        return list(AliasSyncEvent.objects.order_by('id').values_list(
            'address', 'action'))


class StoreTests(StoreCase):

    def test_add_change_remove_restore(self):
        self.assertEqual(self.sync(row('1', 'A'), row('2', 'B')),
                         {'added': 2})
        self.assertEqual(self.sync(row('1', 'A'), row('2', 'B')), {})
        self.assertEqual(self.sync(row('1', 'A2')),
                         {'changed': 1, 'removed': 1})
        self.assertEqual(self.state('1'), ('A2', True, True))
        self.assertEqual(self.state('2'), ('B', True, False))
        self.assertEqual(self.sync(row('1', 'A2')), {})
        self.assertEqual(self.sync(row('1', 'A2'), row('2', 'B2')),
                         {'restored': 1, 'changed': 1})
        self.assertEqual(self.state('2'), ('B2', True, True))
        event = AliasSyncEvent.objects.filter(action='changed').first()
        self.assertEqual(event.detail, 'alias: A -> A2')

    def test_no_value_is_sql_null(self):
        self.sync(row('1'), row('2'))
        self.sync(row('1'))
        self.assertEqual(Capcode.objects.filter(
            source_data__isnull=True).count(), 1)

    def test_filter_and_plugins_stay(self):
        self.sync(row('1', 'A'))
        Capcode.objects.update(ignore=True, pluginconf={'Telegram': {'c': 1}})
        self.sync(row('1', 'B', ignore=False, pluginconf={'evil': 1}, id=99))
        cap = Capcode.objects.get()
        self.assertEqual((cap.alias, cap.ignore, cap.pluginconf),
                         ('B', True, {'Telegram': {'c': 1}}))

    def test_local_alias_stays_until_use_source(self):
        cap = Capcode.objects.create(address='1', alias='Mine',
                                     pluginconf={'x': 1})
        other = Capcode.objects.create(address='9', alias='Only here')
        self.assertEqual(self.sync(row('1', 'Theirs')), {'kept local': 1})
        self.assertEqual(self.state('1'), ('Mine', False, True))
        self.assertEqual(self.state('9'), ('Only here', False, False))
        self.assertEqual(alias_source.use_source([cap.pk, other.pk]), 1)
        self.assertEqual(self.state('1'), ('Theirs', True, True))
        self.assertEqual(self.state('9'), ('Only here', False, False))
        cap.refresh_from_db()
        self.assertEqual((cap.agency, cap.pluginconf), ('RFS', {'x': 1}))
        self.assertEqual(alias_source.make_local([cap.pk]), 1)
        self.sync(row('1', 'New name'))
        self.assertEqual(self.state('1'), ('Theirs', False, True))
        self.sync(row('2'))
        self.assertEqual(self.state('1'), ('Theirs', False, False))

    def test_skipped_alias_is_not_marked_removed(self):
        self.sync(row('1', 'A'), row('2', 'B'))
        self.assertEqual(self.sync(row('1', 'A'), row('2', '')),
                         {'skipped': 1})
        self.assertEqual(self.state('2'), ('B', True, True))

    def test_bad_answer_changes_nothing(self):
        self.sync(row('1', 'A'))
        for bad in (body(), b'oops', body(row('2'), row('2'))):
            with mock.patch.object(alias_source, 'fetch',
                                   return_value=(bad, '')), \
                    self.assertRaises(alias_source.SyncError):
                alias_source.run(force=True)
            self.assertEqual(self.state('1'), ('A', True, True))
        self.source.refresh_from_db()
        self.assertIn('two times', self.source.last_error)
        self.assertEqual(self.source.etag, '"e"')
        self.sync(row('1', 'A'))
        self.source.refresh_from_db()
        self.assertEqual(self.source.last_error, '')

    def test_new_alias_keeps_delivery_of_the_wildcard(self):
        """Pages must not lose their plugin (or a filter) because a more
        specific alias arrives."""
        Capcode.objects.create(address='14_____', alias='All',
                               pluginconf={'Telegram': {'enable': True}})
        Capcode.objects.create(address='1460___', alias='Junk', ignore=True)
        self.sync(row('1460480'), row('1411111'), row('145____'),
                  row('9999999'))
        got = {c.address: (c.ignore, c.pluginconf)
               for c in Capcode.objects.filter(from_source=True)}
        self.assertEqual(got, {
            '1460480': (True, {}),
            '1411111': (False, {'Telegram': {'enable': True}}),
            '145____': (False, {'Telegram': {'enable': True}}),
            '9999999': (False, {})})

    def test_old_messages_get_the_new_alias(self):
        ids = [ingest.ingest({'address': a, 'message': 'm'})
               for a in ('1', '2')]
        self.sync(row('1', 'Goulburn'))
        self.assertEqual([Message.objects.get(pk=i).alias_id for i in ids],
                         [Capcode.objects.get().pk, None])
        with connection.cursor() as cursor:
            cursor.execute('SELECT rowid FROM messages_search WHERE '
                           "messages_search MATCH 'Goulburn'")
            self.assertEqual(cursor.fetchall(), [(ids[0],)])

    def test_failed_relink_offers_the_manual_refresh(self):
        with mock.patch.object(queries, 'relink_messages',
                               side_effect=RuntimeError), \
                self.assertLogs('paging.alias_source', 'ERROR'):
            self.assertEqual(self.sync(row('1')), {'added': 1})
        self.assertIs(settings_store.get('aliases.refreshRequired'), True)

    def test_remove_source_keeps_all_aliases(self):
        Capcode.objects.create(address='1', alias='Mine')
        self.sync(row('1'), row('2'))
        alias_source.remove_source()
        self.assertEqual(set(Capcode.objects.values_list(
            'address', 'from_source', 'source_data')),
            {('1', False, None), ('2', False, None)})
        self.assertIsNone(alias_source.run(force=True))

    def test_event_log_has_a_limit(self):
        with mock.patch.object(alias_source, 'MAX_EVENTS', 3):
            self.sync(*[row(str(n)) for n in range(5)])
        self.assertEqual([a for a, _ in self.actions()], ['2', '3', '4'])

    def test_two_servers_as_source_of_each_other(self):
        """An alias from the source never goes back to it, so a delete at
        the source cannot return."""
        self.sync(row('1'))
        Capcode.objects.create(address='2', alias='Mine')
        addresses = [a['address'] for a in
                     json.loads(alias_source.feed()[0])['aliases']]
        self.assertEqual(addresses, ['2'])


# Legacy: one statement. Slow, but the reference for the result (C3).
REFERENCE_SQL = (
    'UPDATE messages SET alias_id = (%(sub)s) '
    'WHERE alias_id IS NOT (%(sub)s)' % {
        'sub': ('SELECT c.id FROM capcodes c '
                'WHERE messages.address LIKE c.address '
                "ORDER BY REPLACE(c.address, '_', '%%') DESC, c.id ASC "
                'LIMIT 1')})


def reference_changes():
    with connection.cursor() as cursor:
        cursor.execute(REFERENCE_SQL, [])
        return cursor.rowcount


class RelinkTests(TestCase):

    def test_same_result_as_the_legacy_sql(self):
        for address in ('1234567', '1234568', '1299999', '77', 'abc'):
            Message.objects.create(address=address, message='m', source='s',
                                   timestamp=1)
        for address in ('1234567', '12345__', '12%', '%8', 'ABC'):
            Capcode.objects.create(address=address, alias=address)
        self.assertEqual(queries.relink_messages(), 4)
        self.assertEqual(reference_changes(), 0)
        Capcode.objects.filter(address='1234567').delete()
        self.assertEqual(queries.relink_messages(), 1)
        self.assertEqual(reference_changes(), 0)

    def flag(self):
        return settings_store.get('aliases.refreshRequired')

    def test_refresh_clears_the_flag(self):
        settings_store.set_value('aliases.refreshRequired', True)
        queries.refresh_aliases()
        self.assertIs(self.flag(), False)

    def test_alias_change_during_a_refresh_keeps_the_flag(self):
        with mock.patch.object(
                queries, 'relink_messages',
                side_effect=lambda: alias_source.aliases_changed()):
            queries.refresh_aliases()
        self.assertIs(self.flag(), True)

    def test_failed_refresh_sets_the_flag(self):
        with mock.patch.object(queries, 'relink_messages',
                               side_effect=RuntimeError), \
                self.assertRaises(RuntimeError):
            queries.refresh_aliases()
        self.assertIs(self.flag(), True)


class RunTests(StoreCase):

    def test_due(self):
        now = 10000
        src = self.source
        for next_check, due in ((0, True), (now, True), (now + 1, False),
                                (now + 300, False), (now + 301, True)):
            src.next_check = next_check
            self.assertIs(alias_source.is_due(src, now), due, next_check)
        src.enabled = False
        self.assertFalse(alias_source.is_due(src, now))

    def test_only_one_claim(self):
        self.assertIsNotNone(alias_source._claim(False))
        self.assertIsNone(alias_source._claim(False))
        self.assertIsNotNone(alias_source._claim(True))

    def test_not_changed(self):
        self.sync(row('1'))
        with mock.patch.object(alias_source, 'fetch',
                               return_value=(None, '"e"')) as fetch:
            self.assertEqual(alias_source.run(force=True), {})
        fetch.assert_called_once_with('http://source.test', 'k', '"e"')

    def during_fetch(self, action):
        def fetch(*args):
            action()
            return body(row('1')), '"new"'
        with mock.patch.object(alias_source, 'fetch', side_effect=fetch):
            return alias_source.run(force=True)

    def test_run_that_lost_its_claim_stores_nothing(self):
        for action in (
                lambda: AliasSource.objects.update(token=''),
                lambda: AliasSource.objects.update(enabled=False),
                lambda: AliasSource.objects.all().delete()):
            self.assertIsNone(self.during_fetch(action))
            self.assertFalse(Capcode.objects.exists())
            AliasSource.objects.update_or_create(pk=1, defaults={
                'url': 'http://source.test', 'enabled': True})

    def test_local_change_asks_for_the_full_list(self):
        self.sync(row('1'))
        alias_source.aliases_changed()
        self.source.refresh_from_db()
        self.assertEqual(self.source.etag, '')

    def test_same_failure_is_logged_once(self):
        with mock.patch.object(alias_source, 'fetch',
                               side_effect=alias_source.SyncError('down')):
            with self.assertLogs('paging.alias_source', 'WARNING'):
                self.assertRaises(alias_source.SyncError, alias_source.run,
                                  True)
            with self.assertNoLogs('paging.alias_source', 'WARNING'):
                self.assertRaises(alias_source.SyncError, alias_source.run,
                                  True)

    def test_tick_never_raises(self):
        with mock.patch.object(alias_scheduler.connections, 'close_all'):
            for error in (alias_source.SyncError('x'), RuntimeError('y')):
                with mock.patch.object(alias_source, 'run',
                                       side_effect=error), \
                        mock.patch.object(alias_scheduler.log, 'exception'):
                    alias_scheduler.tick()


class Handler(http.server.BaseHTTPRequestHandler):
    seen = []

    def do_GET(self):
        self.seen.append((self.path, self.headers.get('apikey')))
        mode = self.path.split('/')[1]
        if mode == 'redirect':
            self.send_response(302)
            self.send_header('Location', '/ok/api/aliasFeed')
            self.end_headers()
            return
        if mode.isdigit():
            self.send_response(int(mode))
            self.end_headers()
            return
        if self.headers.get('If-None-Match') == '"v1"':
            self.send_response(304)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('ETag', '"v1"' if mode == 'ok' else 'bad\x01')
        if mode == 'short':
            self.send_header('Content-Length', '500')
        self.end_headers()
        try:
            for _ in range(200 if mode in ('big', 'slow') else 1):
                self.wfile.write(b'x' * 100)
                if mode == 'slow':
                    self.wfile.flush()
                    time.sleep(0.02)
        except OSError:
            pass

    def log_message(self, *args):
        pass


class FetchTests(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                     Handler)
        threading.Thread(target=cls.server.serve_forever,
                         daemon=True).start()
        cls.url = 'http://127.0.0.1:%d/' % cls.server.server_port
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        Handler.seen.clear()

    def refused(self, mode, text, key='k'):
        with self.assertRaisesRegex(alias_source.SyncError, text) as caught:
            alias_source.fetch(self.url + mode, key)
        return str(caught.exception)

    def test_answers(self):
        self.assertEqual(alias_source.fetch(self.url + 'ok/', 'k'),
                         (b'x' * 100, '"v1"'))
        self.assertEqual(alias_source.fetch(self.url + 'ok', 'k', '"v1"'),
                         (None, '"v1"'))
        self.assertEqual(alias_source.fetch(self.url + 'odd', 'k')[1], '')
        self.assertEqual(Handler.seen[0], ('/ok/api/aliasFeed', 'k'))

    def test_failures(self):
        self.refused('401', 'refused the API key')
        self.refused('404', 'no alias feed')
        self.refused('500', 'HTTP 500')
        self.refused('304', 'HTTP 304')   # We sent no ETag.
        self.refused('short', 'not complete|failed')
        with mock.patch.object(alias_source, 'MAX_BYTES', 5000):
            self.refused('big', 'larger')
        with mock.patch.object(alias_source, 'FETCH_DEADLINE', 0.2):
            self.refused('slow', 'too slow')
        with self.assertRaisesRegex(alias_source.SyncError, 'No connection'):
            alias_source.fetch('http://127.0.0.1:1', 'k')
        for url in ('file:///etc/passwd', 'ftp://x/y', '', 'http://'):
            with self.assertRaises(alias_source.SyncError):
                alias_source.fetch(url, 'k')

    def test_redirect_does_not_get_the_key(self):
        self.refused('redirect', 'redirect')
        self.assertEqual(len(Handler.seen), 1)

    def test_key_is_not_in_an_error(self):
        text = self.refused('ok', 'not valid', key='secret\nX: y')
        self.assertNotIn('secret', text)
