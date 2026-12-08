from django.db import connection
from django.test import TestCase

from paging import search, settings_store
from paging.models import Capcode, Message


def search_rows(term):
    """Return sorted (rowid, alias, agency) for an FTS5 MATCH query."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT rowid, alias, agency FROM messages_search '
                       'WHERE messages_search MATCH %s ORDER BY rowid',
                       [term])
        return cursor.fetchall()


class SearchIndexTests(TestCase):

    def setUp(self):
        self.fire = Capcode.objects.create(address='1234567',
                                           alias='Fire Brigade',
                                           agency='FIRE')
        self.msg = Message.objects.create(address='1234567',
                                          message='Structure fire Main St',
                                          source='T', timestamp=1,
                                          alias=self.fire)

    def test_insert_is_indexed_with_alias(self):
        self.assertEqual(search_rows('structure'),
                         [(self.msg.id, 'Fire Brigade', 'FIRE')])
        self.assertEqual(search_rows('agency:FIRE'),
                         [(self.msg.id, 'Fire Brigade', 'FIRE')])

    def test_message_update_reindexes(self):
        self.msg.message = 'Grass fire'
        self.msg.save()
        self.assertEqual(search_rows('structure'), [])
        self.assertEqual(len(search_rows('grass')), 1)

    def test_capcode_rename_updates_index(self):
        # Legacy bug: the FTS3 index kept the old alias.
        self.fire.alias = 'Fire and Rescue'
        self.fire.agency = 'FRNSW'
        self.fire.save()
        self.assertEqual(search_rows('structure'),
                         [(self.msg.id, 'Fire and Rescue', 'FRNSW')])
        self.assertEqual(search_rows('agency:FIRE'), [])

    def test_capcode_delete_clears_alias(self):
        self.fire.delete()
        self.msg.refresh_from_db()
        self.assertIsNone(self.msg.alias_id)
        self.assertEqual(search_rows('structure'),
                         [(self.msg.id, None, None)])

    def test_message_delete_removes_row(self):
        self.msg.delete()
        self.assertEqual(search_rows('structure'), [])

    def test_rebuild_matches_triggers(self):
        with connection.cursor() as cursor:
            cursor.execute('DELETE FROM messages_search')
        self.assertEqual(search_rows('structure'), [])
        search.rebuild()
        self.assertEqual(search_rows('structure'),
                         [(self.msg.id, 'Fire Brigade', 'FIRE')])


class SettingsStoreTests(TestCase):

    def test_default_when_not_stored(self):
        self.assertEqual(settings_store.get('messages.defaultLimit'), 20)

    def test_set_and_get(self):
        settings_store.set_value('messages.pdwMode', True)
        self.assertIs(settings_store.get('messages.pdwMode'), True)
        self.assertIs(settings_store.get_all()['messages.pdwMode'], True)

    def test_get_returns_copy(self):
        value = settings_store.get('messages.replaceText')
        value.append({'match': 'x'})
        self.assertEqual(len(settings_store.get('messages.replaceText')), 2)

    def test_unknown_key(self):
        with self.assertRaises(settings_store.UnknownSetting):
            settings_store.get('database.type')
        with self.assertRaises(settings_store.UnknownSetting):
            settings_store.set_value('database.type', 'mysql')

    def test_type_is_checked(self):
        with self.assertRaises(TypeError):
            settings_store.set_value('messages.defaultLimit', True)
        with self.assertRaises(TypeError):
            settings_store.set_value('messages.pdwMode', 1)
