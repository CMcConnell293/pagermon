from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase

from accounts.models import User
from paging import settings_store
from paging.models import Capcode, Message


def make_user(username, role='user', active=True):
    user = User(username=username, email=username + '@example.com',
                role=role, is_active=active, first_name='G')
    user.set_password('a-long-test-password')
    user.save()
    return user


class AdminTestCase(TestCase):

    def setUp(self):
        self.admin = make_user('admin1', role='admin')
        self.client = Client()
        self.client.force_login(self.admin)


class AccessTests(AdminTestCase):

    def test_only_active_admin_sessions(self):
        paths = ['/admin', '/admin/aliases', '/admin/aliases/new',
                 '/admin/users', '/admin/users/new', '/admin/aliases/export']
        for path in paths:
            self.assertEqual(self.client.get(path).status_code, 200, path)
        for client in (Client(), self._client_for(make_user('user1'))):
            for path in paths:
                resp = client.get(path)
                self.assertEqual((resp.status_code, resp['Location']),
                                 (302, '/'), path)
        resp = Client().post('/admin/aliases/delete', {'selected': ['1']})
        self.assertEqual(resp.status_code, 302)

    def test_posts_need_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        cap = Capcode.objects.create(address='1', alias='a')
        resp = client.post('/admin/aliases/%d/delete' % cap.id)
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(Capcode.objects.filter(pk=cap.id).exists())

    @staticmethod
    def _client_for(user):
        client = Client()
        client.force_login(user)
        return client


class AliasTests(AdminTestCase):

    def form(self, **extra):
        return dict({'address': '1234567', 'agency': 'FIRE', 'icon': 'fire',
                     'color': '#c00000', 'alias': 'Fire Brigade'}, **extra)

    def test_create_edit_delete(self):
        resp = self.client.post('/admin/aliases/new', self.form())
        cap = Capcode.objects.get(address='1234567')
        self.assertEqual(resp['Location'], '/admin/aliases/%d' % cap.id)
        self.assertIs(settings_store.get('aliases.refreshRequired'), True)
        self.client.post('/admin/aliases/%d' % cap.id,
                         self.form(alias='Renamed', ignore='on'))
        cap.refresh_from_db()
        self.assertEqual((cap.alias, cap.ignore), ('Renamed', True))
        self.client.post('/admin/aliases/%d/delete' % cap.id)
        self.assertFalse(Capcode.objects.exists())

    def test_validation(self):
        Capcode.objects.create(address='1234567', alias='x')
        resp = self.client.post('/admin/aliases/new', self.form(
            color='red;background:url(x)', icon='fire" onmouseover="x'))
        self.assertContains(resp, 'Address already exists!')
        self.assertContains(resp, 'Edit Existing')
        self.assertContains(resp, 'Use a # colour code')
        self.assertContains(resp, 'Use a Font Awesome icon name')
        self.assertEqual(Capcode.objects.count(), 1)

    def test_named_colour_allowed(self):
        self.client.post('/admin/aliases/new', self.form(color='red'))
        self.assertEqual(Capcode.objects.get().color, 'red')

    def test_create_alias_from_messages_page(self):
        resp = self.client.get('/admin/aliases/new?address=7654321')
        self.assertContains(resp, 'value="7654321"')

    def test_plugin_settings_per_alias(self):
        settings_store.set_value('plugins', {
            'Pushover': {'enable': True}, 'Telegram': {'enable': False}})
        cap = Capcode.objects.create(address='1', alias='a', icon='fire',
                                     agency='F',
                                     pluginconf={'Telegram': {'chat': '9'}})
        page = self.client.get('/admin/aliases/%d' % cap.id)
        self.assertContains(page, 'plugin__Pushover__group')
        self.assertNotContains(page, 'plugin__Telegram__chat')
        self.client.post('/admin/aliases/%d' % cap.id, self.form(
            address='1', **{'plugin__Pushover__enable': 'on',
                            'plugin__Pushover__group': 'ukey',
                            'plugin__Pushover__priority': '2'}))
        cap.refresh_from_db()
        self.assertEqual(cap.pluginconf['Pushover']['group'], 'ukey')
        self.assertEqual(cap.pluginconf['Pushover']['priority'],
                         {'value': '2', 'text': 'Emergency Priority'})
        # Settings of a disabled plugin are kept.
        self.assertEqual(cap.pluginconf['Telegram'], {'chat': '9'})

    def test_bulk_delete_and_refresh(self):
        a = Capcode.objects.create(address='123____', alias='wild')
        b = Capcode.objects.create(address='2', alias='b')
        msg = Message.objects.create(address='1234567', message='m',
                                     source='s')
        self.client.post('/admin/aliases/delete',
                         {'selected': [str(b.id), 'x']})
        self.assertEqual(list(Capcode.objects.values_list('id', flat=True)),
                         [a.id])
        self.client.post('/admin/aliases/refresh')
        msg.refresh_from_db()
        self.assertEqual(msg.alias_id, a.id)
        self.assertIs(settings_store.get('aliases.refreshRequired'), False)

    def test_export(self):
        Capcode.objects.create(address='1', alias='One, "quoted"')
        resp = self.client.get('/admin/aliases/export')
        self.assertEqual(resp['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn(b'1,"One, ""quoted""",', resp.content)

    def upload(self, text, name='a.csv'):
        return self.client.post('/admin/aliases/import', {
            'importcsv': SimpleUploadedFile(name, text.encode('utf-8'))})

    def test_import_creates_and_updates(self):
        existing = Capcode.objects.create(
            address='1', alias='Old', agency='A', icon='fire', color='red',
            pluginconf={'Gotify': {'enable': True}})
        resp = self.upload(
            '﻿address,alias,agency,color,icon,ignore,pluginconf\n'
            '1,New name,,,,0,\n'
            '2,Two,AMB,#00ff00,ambulance,1,"{""Slack"": {}}"\n'
            '3,Bad,,not a colour!,,,\n'
            ',NoAddress,,,,,\n')
        self.assertContains(resp, 'Import Results')
        existing.refresh_from_db()
        self.assertEqual((existing.alias, existing.agency, existing.color,
                          existing.pluginconf),
                         ('New name', 'A', 'red',
                          {'Gotify': {'enable': True}}))
        two = Capcode.objects.get(address='2')
        self.assertEqual((two.ignore, two.pluginconf), (True, {'Slack': {}}))
        self.assertFalse(Capcode.objects.filter(address='3').exists())
        html = resp.content.decode()
        self.assertEqual(html.count('>created<'), 1)
        self.assertEqual(html.count('>updated<'), 1)
        self.assertEqual(html.count('failed:'), 2)

    def test_import_bad_files(self):
        resp = self.upload('alias,agency\nx,y\n')
        self.assertContains(resp, 'must have')
        resp = self.client.post('/admin/aliases/import', {
            'importcsv': SimpleUploadedFile('x.csv', b'\xff\xfe\x00bad')})
        self.assertContains(resp, 'not UTF-8')
        resp = self.upload('address,alias\n1,<script>x</script>\n')
        self.assertNotContains(resp, '<script>x</script>')


class UserAdminTests(AdminTestCase):

    def form(self, **extra):
        return dict({'username': 'newuser', 'first_name': 'N',
                     'last_name': '', 'email': 'n@example.com',
                     'role': 'user', 'status': 'active',
                     'password': 'b-new-long-pass-1'}, **extra)

    def test_create_edit_password_delete(self):
        self.client.post('/admin/users/new', self.form())
        user = User.objects.get(username='newuser')
        self.assertTrue(user.check_password('b-new-long-pass-1'))
        self.client.post('/admin/users/%d' % user.id, self.form(
            status='disabled', role='admin'))
        user.refresh_from_db()
        self.assertEqual((user.is_active, user.role), (False, 'admin'))
        self.client.post('/admin/users/%d/password' % user.id, {
            'new_password1': 'c-other-long-pass', 'new_password2':
            'c-other-long-pass'})
        user.refresh_from_db()
        self.assertTrue(user.check_password('c-other-long-pass'))
        self.client.post('/admin/users/%d/delete' % user.id)
        self.assertFalse(User.objects.filter(pk=user.id).exists())

    def test_weak_password_rejected(self):
        resp = self.client.post('/admin/users/new',
                                self.form(password='123'))
        self.assertContains(resp, 'too short')
        user = make_user('u2')
        self.client.post('/admin/users/%d/password' % user.id, {
            'new_password1': 'a', 'new_password2': 'b'})
        user.refresh_from_db()
        self.assertTrue(user.check_password('a-long-test-password'))

    def test_cannot_lock_out_yourself_or_last_admin(self):
        me = self.admin.id
        resp = self.client.post('/admin/users/%d' % me, self.form(
            username='admin1', email='admin1@example.com', role='user'))
        self.assertContains(resp, 'cannot remove your own admin role')
        self.client.post('/admin/users/%d/delete' % me)
        self.client.post('/admin/users/delete', {'selected': [str(me)]})
        self.assertTrue(User.objects.filter(pk=me).exists())
        # Another admin cannot demote the last active admin either.
        other = make_user('admin2', role='admin')
        client = Client()
        client.force_login(other)
        self.admin.is_active = False
        self.admin.save()
        resp = client.post('/admin/users/%d' % other.id, self.form(
            username='admin2', email='admin2@example.com', role='user'))
        self.assertContains(resp, 'cannot remove your own admin role')

    def test_last_admin_check_for_other_user(self):
        other = make_user('admin2', role='admin')
        self.admin.role = 'user'  # acting user stays admin in session
        resp = self.client.post('/admin/users/%d' % other.id, self.form(
            username='admin2', email='admin2@example.com', role='user'))
        self.assertEqual(resp.status_code, 302)  # admin1 still admin
        other.refresh_from_db()
        self.assertEqual(other.role, 'user')
        resp = self.client.post('/admin/users/delete',
                                {'selected': [str(other.id)]})
        self.assertFalse(User.objects.filter(pk=other.id).exists())


class AliasPluginCopyTests(TestCase):

    def setUp(self):
        admin = User(username='admin1', email='a@example.com', role='admin')
        admin.set_password('a-long-test-password')
        admin.save()
        self.client = Client()
        self.client.force_login(admin)

    def test_alias_page_has_a_section_per_enabled_copy(self):
        settings_store.set_value('plugins', {
            'Telegram': {'enable': True},
            'Telegram#2': {'enable': True, '_label': 'VIC'},
            'Telegram#3': {'enable': False}})
        cap = Capcode.objects.create(
            address='1', alias='a', icon='fire', agency='F', pluginconf={
                'Telegram': {'enable': True, 'chat': '1'},
                'Telegram#3': {'chat': '3'}})
        page = self.client.get('/admin/aliases/%d' % cap.id)
        self.assertContains(page, 'Telegram #2 - VIC')
        self.assertContains(page, 'name="plugin__Telegram-2__chat"')
        self.assertNotContains(page, 'plugin__Telegram-3__chat')
        self.client.post('/admin/aliases/%d' % cap.id, {
            'address': '1', 'alias': 'a', 'agency': 'F', 'icon': 'fire',
            'color': '', 'plugin__Telegram__enable': 'on',
            'plugin__Telegram__chat': '1',
            'plugin__Telegram-2__enable': 'on',
            'plugin__Telegram-2__chat': '-100200'})
        cap.refresh_from_db()
        self.assertEqual(cap.pluginconf['Telegram'],
                         {'enable': True, 'chat': '1'})
        self.assertEqual(cap.pluginconf['Telegram#2'],
                         {'enable': True, 'chat': '-100200'})
        # A disabled copy keeps its alias settings.
        self.assertEqual(cap.pluginconf['Telegram#3'], {'chat': '3'})
