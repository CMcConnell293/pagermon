import re

from django.test import Client, TestCase

from accounts.models import ApiKey, User
from paging.models import Capcode
from paging import settings_store


def base_post(**extra):
    data = {
        'global__searchLocation': 'bottom', 'global__monitorName': 'PM',
        'global__frontPopupTitle': '', 'global__frontPopupContent': '',
        'messages__maxLimit': '120', 'messages__defaultLimit': '20',
        'messages__iconsize': '', 'messages__duplicateFiltering': 'on',
        'messages__duplicateLimit': '10', 'messages__duplicateTime': '60',
        'messages__duplicateScope': 'address',
    }
    data.update(extra)
    return data


class SettingsPageTests(TestCase):

    def setUp(self):
        self.admin = User(username='admin1', email='a@example.com',
                          role='admin')
        self.admin.set_password('a-long-test-password')
        self.admin.save()
        self.client = Client()
        self.client.force_login(self.admin)

    def test_page_and_access(self):
        self.assertEqual(self.client.get('/admin/settings').status_code, 200)
        user = User(username='u1', email='u@example.com')
        user.save()
        other = Client()
        other.force_login(user)
        self.assertEqual(other.get('/admin/settings')['Location'], '/')
        self.assertEqual(other.post('/admin/settings/keys/new', {
            'name': 'x', 'scope': 'admin'}).status_code, 302)
        self.assertFalse(ApiKey.objects.exists())

    def test_save_scalars(self):
        resp = self.client.post('/admin/settings', base_post(
            **{'messages__pdwMode': 'on', 'messages__defaultLimit': '50',
               'global__searchLocation': 'top',
               'global__frontPopupContent': '<p>Hi<script>x()</script>'
                                            '</p>'}))
        self.assertEqual(resp['Location'], '/admin/settings')
        self.assertIs(settings_store.get('messages.pdwMode'), True)
        self.assertIs(settings_store.get('messages.apiSecurity'), False)
        self.assertEqual(settings_store.get('messages.defaultLimit'), 50)
        self.assertEqual(settings_store.get('global.searchLocation'), 'top')
        self.assertEqual(settings_store.get('global.frontPopupContent'),
                         '<p>Hi</p>')

    def test_duplicate_key_saved_with_spaces(self):
        pattern = r'^\d+ '
        resp = self.client.post('/admin/settings', base_post(
            **{'messages__duplicateKeyRegex': pattern,
               'messages__duplicateKeyReplace': '$1'}))
        self.assertEqual(resp['Location'], '/admin/settings')
        self.assertEqual(settings_store.get('messages.duplicateKeyRegex'),
                         pattern)
        self.assertEqual(settings_store.get('messages.duplicateKeyReplace'),
                         '$1')

    def test_duplicate_key_bad_regex_saves_nothing(self):
        resp = self.client.post('/admin/settings', base_post(
            **{'messages__duplicateKeyRegex': '([A-Z',
               'messages__pdwMode': 'on'}))
        self.assertContains(resp, 'Bad regex')
        self.assertEqual(settings_store.get('messages.duplicateKeyRegex'), '')
        self.assertIs(settings_store.get('messages.pdwMode'), False)

    def test_duplicate_key_needs_a_window(self):
        resp = self.client.post('/admin/settings', base_post(
            **{'messages__duplicateKeyRegex': r'^\d+ ',
               'messages__duplicateLimit': '0',
               'messages__duplicateTime': '0'}))
        self.assertContains(resp, 'to use a key regex')
        self.assertEqual(settings_store.get('messages.duplicateKeyRegex'), '')

    def test_duplicate_scope(self):
        resp = self.client.post('/admin/settings', base_post(
            **{'messages__duplicateScope': 'all'}))
        self.assertEqual(resp['Location'], '/admin/settings')
        self.assertEqual(settings_store.get('messages.duplicateScope'), 'all')
        resp = self.client.post('/admin/settings', base_post(
            **{'messages__duplicateScope': 'all',
               'messages__duplicateLimit': '0',
               'messages__duplicateTime': '0'}))
        self.assertContains(resp, 'to use all capcodes')
        resp = self.client.post('/admin/settings', base_post(
            **{'messages__duplicateScope': 'nonsense'}))
        self.assertEqual(resp.status_code, 200)   # refused, page shown
        self.assertEqual(settings_store.get('messages.duplicateScope'), 'all')

    def test_invalid_values_save_nothing(self):
        resp = self.client.post('/admin/settings', base_post(
            **{'messages__defaultLimit': '500', 'messages__maxLimit': '100',
               'messages__pdwMode': 'on'}))
        self.assertContains(resp, 'Must not be more than the max limit.')
        self.assertIs(settings_store.get('messages.pdwMode'), False)
        resp = self.client.post('/admin/settings', base_post(
            **{'global__searchLocation': 'middle'}))
        self.assertEqual(resp.status_code, 200)

    def test_tables_in_posted_order(self):
        resp = self.client.post('/admin/settings', base_post(**{
            'rt-1-match': 'second', 'rt-1-mode': 'replace',
            'rt-1-replace': 'X',
            'rt-0-match': 'first', 'rt-0-mode': 'highlight',
            'rt-2-match': '', 'rt-2-replace': 'dropped',
            'tpl-0-name': 'RFS', 'tpl-0-agency': 'RFS', 'tpl-0-icon': 'fire',
            'tpl-0-color': '#c00000', 'tpl-0-filter': '1',
        }))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(settings_store.get('messages.replaceText'), [
            {'match': 'first', 'replace': '', 'highlight': True},
            {'match': 'second', 'replace': 'X', 'highlight': 'replace'}])
        self.assertEqual(settings_store.get('aliases.templates'), [
            {'name': 'RFS', 'agency': 'RFS', 'icon': 'fire',
             'color': '#c00000', 'filter': True}])

    def test_bad_template_rejected(self):
        resp = self.client.post('/admin/settings', base_post(**{
            'tpl-0-name': 'x', 'tpl-0-agency': 'y',
            'tpl-0-icon': 'fire" onload="x', 'tpl-0-color': 'red'}))
        self.assertContains(resp, 'bad icon or color')

    def test_plugins(self):
        settings_store.set_value('plugins', {
            'SMTP': {'enable': True, 'password': 'old-secret'},
            'Twitter': {'enable': True}})
        page = self.client.get('/admin/settings').content.decode()
        self.assertNotIn('old-secret', page)
        self.client.post('/admin/settings', base_post(**{
            'plugin__SMTP__enable': 'on', 'plugin__SMTP__server': 'relay',
            'plugin__SMTP__password': '',
            'plugin__SimpleWebhook__URL': 'http://x',
            'plugin__SimpleWebhook__filterMode': '2'}))
        plugins = settings_store.get('plugins')
        self.assertEqual(plugins['SMTP']['password'], 'old-secret')
        self.assertEqual(plugins['SMTP']['server'], 'relay')
        self.assertIs(plugins['SimpleWebhook']['enable'], False)
        self.assertEqual(plugins['SimpleWebhook']['filterMode'],
                         {'value': '2', 'text': 'All messages'})
        self.assertEqual(plugins['Twitter'], {'enable': True})
        resp = self.client.post('/admin/settings', base_post(**{
            'plugin__Gotify__enable': 'on'}))
        self.assertContains(resp, 'Gotify: Gotify URL is required.')

    def test_api_keys(self):
        resp = self.client.post('/admin/settings/keys/new',
                                {'name': 'reader', 'scope': 'ingest'})
        raw = re.search(r'value="(pm_[^"]+)"', resp.content.decode()).group(1)
        key = ApiKey.objects.get()
        self.assertEqual((key.name, key.scope), ('reader', 'ingest'))
        self.assertEqual(ApiKey.objects.authenticate(raw), key)
        page = self.client.get('/admin/settings').content.decode()
        self.assertNotIn(raw, page)
        self.assertIn(key.prefix, page)
        self.client.post('/admin/settings/keys/%d/delete' % key.id)
        self.assertFalse(ApiKey.objects.exists())
        resp = self.client.post('/admin/settings/keys/new',
                                {'name': 'x', 'scope': 'root'})
        self.assertFalse(ApiKey.objects.exists())

    def test_preview_sanitises(self):
        resp = self.client.post('/admin/settings/preview', {
            'html': '<b>x</b><img src=x onerror=y>'})
        self.assertEqual(resp.json(), {'html': '<b>x</b>'})


class PluginCopyTests(TestCase):

    def setUp(self):
        self.admin = User(username='admin1', email='a@example.com',
                          role='admin')
        self.admin.set_password('a-long-test-password')
        self.admin.save()
        self.client = Client()
        self.client.force_login(self.admin)

    def save(self, **fields):
        return self.client.post('/admin/settings', base_post(**fields))

    def gotify_copy(self, token, **extra):
        fields = {'plugin__%s__present' % token: '1',
                  'plugin__%s__enable' % token: 'on',
                  'plugin__%s__URL' % token: 'gotify.example.org',
                  'plugin__%s__APIKey' % token: 'k'}
        fields.update(extra)
        return fields

    def test_page_has_add_buttons_and_templates(self):
        page = self.client.get('/admin/settings').content.decode()
        self.assertIn('data-pm-add-copy="Telegram"', page)
        self.assertIn('id="pm-copy-template-Telegram"', page)
        self.assertIn('name="plugin__Telegram-new__N____present"', page)
        # Before plugins cannot be copied.
        self.assertNotIn('data-pm-add-copy="Filter"', page)
        self.assertNotIn('pm-copy-template-MessageRepeat', page)

    def test_add_copies_get_numbers_from_the_server(self):
        resp = self.save(**self.gotify_copy(
            'Gotify-new7', **{'plugin__Gotify-new7__label': '  VIC  feed '}))
        self.assertEqual(resp['Location'], '/admin/settings')
        plugins = settings_store.get('plugins')
        self.assertEqual(plugins['Gotify#2']['URL'], 'gotify.example.org')
        self.assertEqual(plugins['Gotify#2']['_label'], 'VIC feed')
        self.assertIs(plugins['Gotify#2']['enable'], True)
        self.assertEqual(settings_store.get('plugins.nextCopy'),
                         {'Gotify': 3})
        # Two more in one save; the saved copy is posted as it is now.
        fields = self.gotify_copy('Gotify-2')
        fields.update(self.gotify_copy('Gotify-new1'))
        fields.update(self.gotify_copy('Gotify-new2'))
        self.save(**fields)
        plugins = settings_store.get('plugins')
        self.assertEqual(sorted(k for k in plugins if k.startswith('Gotify')),
                         ['Gotify', 'Gotify#2', 'Gotify#3', 'Gotify#4'])
        # The label was not posted for #2 this time: it is cleared.
        self.assertNotIn('_label', plugins['Gotify#2'])
        page = self.client.get('/admin/settings').content.decode()
        self.assertIn('Gotify #3', page)
        self.assertIn('name="plugin__Gotify-3__URL"', page)

    def test_browser_cannot_choose_a_copy_number(self):
        self.save(**self.gotify_copy('Gotify-5'))
        self.assertNotIn('Gotify#5', settings_store.get('plugins'))

    def test_before_plugins_and_unknown_names_are_not_copied(self):
        self.save(**{'plugin__Filter-new1__present': '1',
                     'plugin__Filter-new1__enable': 'on',
                     'plugin__Bogus-new1__present': '1'})
        self.assertEqual([k for k in settings_store.get('plugins')
                          if '#' in k], [])

    def test_required_fields_of_a_copy(self):
        resp = self.save(**{'plugin__Gotify-new1__present': '1',
                            'plugin__Gotify-new1__enable': 'on',
                            'plugin__Gotify-new1__label': 'VIC'})
        self.assertContains(resp, 'Gotify #2 - VIC: Gotify URL is required.')
        self.assertNotIn('Gotify#2', settings_store.get('plugins'))
        self.assertEqual(settings_store.get('plugins.nextCopy'), {})

    def test_copy_password_is_kept_and_not_shown(self):
        settings_store.set_value('plugins', {
            'SMTP#2': {'enable': False, 'password': 'copy-secret'}})
        page = self.client.get('/admin/settings').content.decode()
        self.assertNotIn('copy-secret', page)
        self.save(**{'plugin__SMTP-2__present': '1',
                     'plugin__SMTP-2__password': ''})
        self.assertEqual(settings_store.get('plugins')['SMTP#2']['password'],
                         'copy-secret')

    def test_delete_removes_alias_settings_and_number_is_not_used_again(self):
        settings_store.set_value('plugins', {
            'Gotify': {'enable': True, 'URL': 'a', 'APIKey': 'k'},
            'Gotify#2': {'enable': True, 'URL': 'b', 'APIKey': 'k'}})
        settings_store.set_value('plugins.nextCopy', {'Gotify': 3})
        one = Capcode.objects.create(address='1', alias='a', pluginconf={
            'Gotify': {'enable': True}, 'Gotify#2': {'enable': True}})
        two = Capcode.objects.create(address='2', alias='b', pluginconf={
            'Pushover': {'enable': True}})
        resp = self.save(**{'plugin__Gotify__enable': 'on',
                            'plugin__Gotify__URL': 'a',
                            'plugin__Gotify__APIKey': 'k',
                            'plugin__Gotify-2__present': '1',
                            'plugin__Gotify-2__delete': 'on'})
        self.assertEqual(resp['Location'], '/admin/settings')
        self.assertNotIn('Gotify#2', settings_store.get('plugins'))
        one.refresh_from_db()
        two.refresh_from_db()
        self.assertEqual(one.pluginconf, {'Gotify': {'enable': True}})
        self.assertEqual(two.pluginconf, {'Pushover': {'enable': True}})
        self.save(**self.gotify_copy('Gotify-new1'))
        plugins = settings_store.get('plugins')
        self.assertIn('Gotify#3', plugins)
        self.assertNotIn('Gotify#2', plugins)

    def test_copy_limit(self):
        from plugins import runner
        settings_store.set_value('plugins', {
            'Gotify#%d' % n: {'enable': False}
            for n in range(2, 2 + runner.MAX_COPIES)})
        resp = self.save(**self.gotify_copy('Gotify-new1'))
        self.assertContains(resp, 'at most %d copies' % runner.MAX_COPIES)
