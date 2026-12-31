"""Alias source (D28): admin pages, and what an admin may change."""

import json
from unittest import mock

from django.test import Client

from accounts.models import ApiKey
from django.core.files.uploadedfile import SimpleUploadedFile
from paging import alias_source
from paging.models import AliasSource, Capcode
from web.tests.test_admin import AdminTestCase, make_user

DATA = {'alias': 'Theirs', 'agency': 'RFS', 'icon': 'fire', 'color': 'red'}
PAGE = '/admin/aliases/source'


class SourceCase(AdminTestCase):

    def setUp(self):
        super().setUp()
        self.source = AliasSource.objects.create(
            pk=1, url='http://a.test', apikey='secret-key', etag='"e"',
            token='run')
        self.synced = Capcode.objects.create(
            address='1', from_source=True, source_data=DATA, **DATA)
        self.removed = Capcode.objects.create(
            address='2', from_source=True, **dict(DATA, alias='Gone'))
        self.local = Capcode.objects.create(
            address='3', alias='Mine', agency='X', icon='fire',
            source_data=DATA)

    def texts(self, resp):
        return ' '.join(str(m) for m in resp.context['messages'])


class PageTests(SourceCase):

    def test_admin_only(self):
        user = Client()
        user.force_login(make_user('plain'))
        urls = [PAGE, PAGE + '/sync', PAGE + '/remove',
                '/admin/aliases/use-source',
                '/admin/aliases/%d/owner' % self.synced.pk]
        for client in (Client(), user):
            for url in urls:
                self.assertEqual(client.post(url)['Location'], '/', url)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.admin)
        for url in urls:
            self.assertEqual(strict.post(url).status_code, 403, url)
        self.assertTrue(AliasSource.objects.exists())

    def test_pages_render_and_do_not_show_the_key(self):
        resp = self.client.get(PAGE)
        self.assertContains(resp, 'http://a.test')
        self.assertNotContains(resp, 'secret-key')
        resp = self.client.get('/admin/aliases')
        self.assertContains(resp, 'removed at source')
        self.assertContains(resp, 'local; source: Theirs')
        for cap, text in ((self.synced, 'comes from the alias source'),
                          (self.removed, 'removed this alias'),
                          (self.local, 'This alias is local')):
            self.assertContains(
                self.client.get('/admin/aliases/%d' % cap.pk), text)
        alias_source.remove_source()
        self.assertNotContains(self.client.get('/admin/aliases'),
                               'Use Source for Selected')
        self.assertEqual(self.client.get(PAGE).status_code, 200)

    def save(self, **data):
        return self.client.post(PAGE, dict({
            'url': 'http://a.test/', 'apikey': '', 'interval': '5',
            'enabled': 'on'}, **data))

    def test_save(self):
        self.assertEqual(self.save(interval='9').status_code, 302)
        self.source.refresh_from_db()
        self.assertEqual(
            (self.source.url, self.source.apikey, self.source.interval,
             self.source.etag, self.source.token),
            ('http://a.test', 'secret-key', 9, '', ''))
        self.assertEqual(AliasSource.objects.count(), 1)

    def test_a_new_server_needs_a_new_key(self):
        self.assertContains(self.save(url='http://evil.test'),
                            'Enter the API key')
        self.source.refresh_from_db()
        self.assertEqual(self.source.url, 'http://a.test')
        self.save(url='http://b.test', apikey='new')
        self.source.refresh_from_db()
        self.assertEqual((self.source.url, self.source.apikey),
                         ('http://b.test', 'new'))

    def test_bad_input(self):
        for url in ('a.test', 'file:///etc/passwd', 'http://u:p@a.test',
                    'http://a.test/?x=1', 'http://a.test:99999', 'http://',
                    'http://a b.test', 'http://[x'):
            self.assertEqual(self.save(url=url, apikey='k').status_code,
                             200, url)
        for extra in ({'apikey': 'a b'}, {'apikey': 'caf\xe9'},
                      {'interval': '0'}, {'interval': '1441'}):
            self.assertEqual(self.save(**extra).status_code, 200, extra)
        self.source.refresh_from_db()
        self.assertEqual(self.source.token, 'run')

    def test_sync_now(self):
        with mock.patch.object(alias_source, 'run',
                               return_value={'added': 2}) as run:
            resp = self.client.post(PAGE + '/sync', follow=True)
        run.assert_called_once_with(force=True)
        self.assertIn('2 added', self.texts(resp))
        with mock.patch.object(alias_source, 'run',
                               side_effect=alias_source.SyncError('no')):
            resp = self.client.post(PAGE + '/sync', follow=True)
        self.assertIn('Sync failed: no', self.texts(resp))

    def test_new_aliases_key(self):
        resp = self.client.post('/admin/settings/keys/new',
                                {'name': 'mat', 'scope': 'aliases'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(ApiKey.objects.get().scope, 'aliases')


class RightsTests(SourceCase):

    def test_edit_of_a_synced_alias_changes_only_the_filter(self):
        self.client.post('/admin/aliases/%d' % self.synced.pk, {
            'address': '99', 'alias': 'Hacked', 'agency': 'Z',
            'icon': 'x', 'color': 'blue', 'ignore': 'on'})
        self.synced.refresh_from_db()
        self.assertEqual((self.synced.address, self.synced.alias,
                          self.synced.agency, self.synced.ignore),
                         ('1', 'Theirs', 'RFS', True))

    def test_synced_alias_without_agency_can_be_saved(self):
        Capcode.objects.filter(pk=self.synced.pk).update(agency=None)
        resp = self.client.post('/admin/aliases/%d' % self.synced.pk,
                                {'ignore': 'on'})
        self.assertEqual(resp.status_code, 302)

    def test_form_save_does_not_undo_a_sync(self):
        from web import admin_forms
        old = Capcode.objects.get(pk=self.synced.pk)
        form = admin_forms.AliasForm({'ignore': 'on'}, instance=old)
        Capcode.objects.filter(pk=old.pk).update(
            alias='Newer', source_data=dict(DATA, alias='Newer'))
        self.assertTrue(form.is_valid())
        form.save()
        self.synced.refresh_from_db()
        self.assertEqual((self.synced.alias, self.synced.source_data['alias'],
                          self.synced.ignore), ('Newer', 'Newer', True))

    def test_new_address_of_a_local_alias_drops_the_source_data(self):
        self.client.post('/admin/aliases/%d' % self.local.pk, {
            'address': '33', 'alias': 'Mine', 'agency': 'X',
            'icon': 'fire', 'color': 'red'})
        self.local.refresh_from_db()
        self.source.refresh_from_db()
        self.assertEqual((self.local.address, self.local.source_data,
                          self.source.etag), ('33', None, ''))

    def test_delete(self):
        for cap, stays in ((self.synced, True), (self.removed, False),
                           (self.local, False)):
            self.client.post('/admin/aliases/%d/delete' % cap.pk)
            self.assertIs(Capcode.objects.filter(pk=cap.pk).exists(), stays)

    def test_delete_selected(self):
        ids = [self.synced.pk, self.removed.pk, self.local.pk]
        resp = self.client.post('/admin/aliases/delete', {'selected': ids},
                                follow=True)
        self.assertEqual(Capcode.objects.get().pk, self.synced.pk)
        self.assertIn('1 not deleted', self.texts(resp))
        self.assertIn('Deleted 2 aliases', self.texts(resp))

    def test_owner_and_use_source(self):
        url = '/admin/aliases/%d/owner'
        self.client.post(url % self.synced.pk, {'owner': 'local'})
        self.client.post(url % self.local.pk, {'owner': 'source'})
        self.synced.refresh_from_db()
        self.local.refresh_from_db()
        self.assertEqual((self.synced.from_source, self.local.from_source,
                          self.local.alias), (False, True, 'Theirs'))
        self.client.post('/admin/aliases/use-source',
                         {'selected': [self.synced.pk]})
        self.synced.refresh_from_db()
        self.assertTrue(self.synced.from_source)

    def test_csv_import(self):
        text = ('address,alias,agency,ignore\n1,Hacked,Z,1\n'
                '3,Mine 2,Y,0\n4,New,N,0\n')
        self.client.post('/admin/aliases/import', {
            'importcsv': SimpleUploadedFile('a.csv', text.encode())})
        self.assertEqual(
            list(Capcode.objects.exclude(address='2').order_by('address')
                 .values_list('alias', 'agency', 'ignore', 'from_source')),
            [('Theirs', 'RFS', True, True), ('Mine 2', 'Y', False, False),
             ('New', 'N', False, False)])

    def test_api(self):
        key = 'admin-key-for-tests-0123456789abcdef'
        ApiKey.objects.add_existing_key('a', 'admin', key)

        def post(**fields):
            return Client().post(
                '/api/capcodes', json.dumps(dict(
                    DATA, id=self.synced.pk, address='1', **fields)),
                content_type='application/json', headers={'apikey': key})
        self.assertEqual(post(ignore=1).status_code, 200)
        self.synced.refresh_from_db()
        self.assertEqual((self.synced.ignore, self.synced.from_source),
                         (True, True))
        DATA_BAD = {'id': self.synced.pk, 'address': '1', 'alias': 'Hacked'}
        resp = Client().post('/api/capcodes', DATA_BAD,
                             headers={'apikey': key})
        self.assertEqual(resp.status_code, 409)
        self.synced.refresh_from_db()
        self.assertEqual(self.synced.alias, 'Theirs')
