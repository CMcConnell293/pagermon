import json
import re

from django.test import Client, TestCase

from accounts.models import ApiKey, User
from paging import settings_store
from paging.models import Message
from web.middleware import POLICY
from web.sanitize import clean_html


def page_config(resp):
    match = re.search(r'<script id="pm-config" type="application/json">'
                      r'(.*?)</script>', resp.content.decode(), re.S)
    return json.loads(match.group(1))


class MessagesPageTests(TestCase):

    def setUp(self):
        self.client = Client()

    def login(self, role):
        user = User(username=role, email=role + '@example.com', role=role)
        user.set_password('a-long-test-password')
        user.save()
        self.client.force_login(user)

    def test_anon_page(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Security-Policy'], POLICY)
        html = resp.content.decode()
        self.assertIn('Sign In', html)
        self.assertNotIn('Admin <span', html)
        self.assertNotIn('<script>', html)  # No inline script (CSP).
        self.assertEqual(page_config(resp)['loggedIn'], False)

    def test_head_and_legacy_page_route(self):
        self.assertEqual(self.client.head('/').status_code, 200)
        self.assertEqual(self.client.get('/3').status_code, 200)

    def test_api_security_redirects(self):
        settings_store.set_value('messages.apiSecurity', True)
        resp = self.client.get('/')
        self.assertEqual((resp.status_code, resp['Location']),
                         (302, '/auth/login'))
        self.login('user')
        self.assertEqual(self.client.get('/').status_code, 200)

    def test_hidden_columns(self):
        settings_store.set_value('messages.HideCapcode', True)
        settings_store.set_value('messages.HideSource', True)
        html = self.client.get('/').content.decode()
        self.assertNotIn('>Capcode<', html)
        self.assertNotIn('>Src<', html)
        self.login('admin')
        resp = self.client.get('/')
        self.assertIn('>Capcode<', resp.content.decode())
        self.assertEqual(page_config(resp)['isAdmin'], True)

    def test_front_popup_is_sanitised(self):
        settings_store.set_value('global.frontPopupEnable', True)
        settings_store.set_value('global.frontPopupTitle', '<b>T</b>')
        settings_store.set_value(
            'global.frontPopupContent',
            '<p onclick="x()">Hi <a href="javascript:alert(1)">l</a>'
            '<script>alert(1)</script><img src=x onerror=y></p>')
        html = self.client.get('/').content.decode()
        self.assertIn('&lt;b&gt;T&lt;/b&gt;', html)  # Title is text.
        self.assertIn('<p>Hi <a rel="noopener noreferrer">l</a></p>', html)
        for bad in ('onclick', 'javascript:', '<script>alert', 'onerror'):
            self.assertNotIn(bad, html)

    def test_page_config_is_escaped_json(self):
        settings_store.set_value('global.monitorName', '</script><b>x')
        html = self.client.get('/').content.decode()
        self.assertNotIn('</script><b>x', html)

    def test_static_files_are_served(self):
        for path in ('/static/web/js/messages.js',
                     '/static/vendor/bootswatch-paper-3.3.7/css/'
                     'bootstrap.min.css',
                     '/static/vendor/fontawesome-free-5.15.4/webfonts/'
                     'fa-solid-900.woff2'):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, path)
            if hasattr(resp, 'close'):
                resp.close()

    def test_no_external_urls_in_css(self):
        from django.contrib.staticfiles import finders
        for path in ('vendor/bootswatch-paper-3.3.7/css/bootstrap.min.css',
                     'vendor/fontawesome-free-5.15.4/css/all.min.css',
                     'vendor/roboto-5.2.5/roboto.css', 'web/css/style.css'):
            with open(finders.find(path), encoding='utf-8') as handle:
                text = handle.read()
            self.assertNotRegex(text, r'url\(["\']?(https?:)?//', path)
            self.assertNotIn('@import', text, path)


class SanitizeTests(TestCase):

    def test_allowed_markup_kept(self):
        self.assertEqual(clean_html('<b>a</b><a href="https://x.org">l</a>'),
                         '<b>a</b><a href="https://x.org" '
                         'rel="noopener noreferrer">l</a>')

    def test_none(self):
        self.assertEqual(clean_html(None), '')


class SearchPollingTests(TestCase):

    def test_search_since_id(self):
        key = 'poll-key-0123456789abcdefghijklmnop'
        ApiKey.objects.add_existing_key('k', 'admin', key)
        for text in ('fire one', 'other', 'fire two'):
            Message.objects.create(address='1', message=text, source='s',
                                   timestamp=1)
        first = Message.objects.order_by('id').first().id
        data = self.client.get('/api/messageSearch', {
            'q': 'fire', 'since_id': first}).json()
        self.assertEqual([m['message'] for m in data['messages']],
                         ['fire two'])
