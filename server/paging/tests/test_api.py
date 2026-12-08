"""API tests for cases the contract fixtures do not cover."""

import json
from unittest import mock

from django.test import Client, TestCase

from accounts.models import ApiKey, User
from paging import settings_store
from paging.models import Capcode, Message

ADMIN_KEY = 'admin-key-for-tests-0123456789abcdef'
INGEST_KEY = 'ingest-key-for-tests-0123456789abcdef'


class ApiTestCase(TestCase):

    def setUp(self):
        ApiKey.objects.add_existing_key('admin', 'admin', ADMIN_KEY)
        ApiKey.objects.add_existing_key('ingest', 'ingest', INGEST_KEY)
        self.fire = Capcode.objects.create(address='1234567',
                                           alias='Fire Brigade',
                                           agency='FIRE')
        self.client = Client()

    def post_message(self, payload, key=INGEST_KEY, as_json=False,
                     path='/api/messages'):
        headers = {'apikey': key} if key else {}
        if as_json:
            return self.client.post(path, json.dumps(payload),
                                    content_type='application/json',
                                    headers=headers)
        return self.client.post(path, payload, headers=headers)

    def make_user(self, role):
        user = User(username=role, email='%s@example.com' % role, role=role)
        user.set_password('a-long-test-password')
        user.save()
        return user


class IngestTests(ApiTestCase):

    def test_form_and_json(self):
        r1 = self.post_message({'address': '1234567', 'message': 'a',
                                'datetime': '100', 'source': 'S'})
        r2 = self.post_message({'address': 1234567, 'message': 'b',
                                'datetime': 101}, as_json=True)
        self.assertEqual((r1.status_code, r2.status_code), (200, 200))
        m1 = Message.objects.get(id=int(r1.content))
        m2 = Message.objects.get(id=int(r2.content))
        self.assertEqual((m1.timestamp, m1.source, m1.alias_id),
                         (100, 'S', self.fire.id))
        self.assertEqual((m2.address, m2.source), ('1234567', 'UNK'))

    @mock.patch('paging.ingest.time.time', return_value=1796700000.5)
    def test_missing_or_bad_datetime_uses_receive_time(self, _time):
        for value in (None, '', 'garbage', '-5', 'nan', 'inf', True):
            payload = {'address': '1', 'message': 'm %r' % (value,)}
            if value is not None:
                payload['datetime'] = value
            resp = self.post_message(payload, as_json=True)
            self.assertEqual(resp.status_code, 200, value)
            msg = Message.objects.get(id=int(resp.content))
            self.assertEqual(msg.timestamp, 1796700000, value)

    def test_receive_time_sorts_first(self):
        self.post_message({'address': '1', 'message': 'old',
                           'datetime': 1700000000})
        new_id = int(self.post_message({'address': '1',
                                        'message': 'no time'}).content)
        data = self.client.get('/api/messages').json()
        self.assertEqual(data['messages'][0]['id'], new_id)

    def test_bad_input(self):
        cases = [
            ({'address': '1'}, False, 500),
            ({'message': 'x'}, False, 500),
            ({'address': '', 'message': 'x'}, False, 500),
            ({'address': '1' * 256, 'message': 'x'}, False, 500),
            (['not', 'a', 'dict'], True, 400),
        ]
        for payload, as_json, status in cases:
            resp = self.post_message(payload, as_json=as_json)
            self.assertEqual(resp.status_code, status, payload)
        resp = self.client.post('/api/messages', '{bad json',
                                content_type='application/json',
                                headers={'apikey': INGEST_KEY})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Message.objects.count(), 0)

    def test_hostile_address_is_data(self):
        for address in ('12"34567', "12'34567", '%', '_______',
                        "1' OR '1'='1"):
            resp = self.post_message({'address': address, 'message': address,
                                      'datetime': 1})
            self.assertEqual(resp.status_code, 200, address)
        # '%' and '_______' are stored as text, not used as patterns.
        self.assertEqual(Message.objects.filter(alias__isnull=False).count(),
                         0)

    def test_post_alias_route_and_trailing_slash(self):
        for path in ('/post/messages', '/api/messages/'):
            resp = self.post_message({'address': '1', 'message': path},
                                     path=path)
            self.assertEqual(resp.status_code, 200, path)


class IngestAuthTests(ApiTestCase):

    def test_keys_and_sessions(self):
        payload = {'address': '1', 'message': 'x', 'datetime': 1}
        self.assertEqual(self.post_message(payload, key=None).status_code,
                         401)
        self.assertEqual(self.post_message(payload, key='wrong').status_code,
                         401)
        self.client.force_login(self.make_user('user'))
        self.assertEqual(self.post_message(payload, key=None).status_code,
                         401)

    def test_admin_session_needs_csrf(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.make_user('admin'))
        payload = {'address': '1', 'message': 'x', 'datetime': 1}
        resp = csrf_client.post('/api/messages', payload)
        self.assertEqual(resp.status_code, 403)
        csrf_client.get('/api/messages')  # No token cookie yet.
        token = 'a' * 32
        csrf_client.cookies['csrftoken'] = token
        resp = csrf_client.post('/api/messages', payload,
                                headers={'X-CSRFToken': token})
        self.assertEqual(resp.status_code, 200)

    def test_api_key_needs_no_csrf(self):
        csrf_client = Client(enforce_csrf_checks=True)
        resp = csrf_client.post('/api/messages',
                                {'address': '1', 'message': 'x'},
                                headers={'apikey': INGEST_KEY})
        self.assertEqual(resp.status_code, 200)

    def test_ingest_key_is_not_admin(self):
        ingest = {'apikey': INGEST_KEY}
        admin = {'apikey': ADMIN_KEY}
        self.assertEqual(self.client.get('/api/capcodes',
                                         headers=ingest).status_code, 401)
        self.assertEqual(self.client.get('/api/capcodes',
                                         headers=admin).status_code, 200)
        settings_store.set_value('messages.apiSecurity', True)
        self.assertEqual(self.client.get('/api/messages',
                                         headers=ingest).status_code, 401)
        self.assertEqual(self.client.get('/api/messages',
                                         headers=admin).status_code, 200)

    def test_bad_key_ignored_when_reads_are_open(self):
        resp = self.client.get('/api/messages', headers={'apikey': 'wrong'})
        self.assertEqual(resp.status_code, 200)

    def test_disabled_admin_session(self):
        user = self.make_user('admin')
        self.client.force_login(user)
        user.is_active = False
        user.save()
        resp = self.post_message({'address': '1', 'message': 'x'}, key=None)
        self.assertEqual(resp.status_code, 401)


class DuplicateTests(ApiTestCase):

    def post(self, message, stamp, address='1'):
        return self.post_message({'address': address, 'message': message,
                                  'datetime': stamp}).content.decode()

    def set_rules(self, limit, window, enabled=True):
        settings_store.set_value('messages.duplicateFiltering', enabled)
        settings_store.set_value('messages.duplicateLimit', limit)
        settings_store.set_value('messages.duplicateTime', window)

    def test_time_window(self):
        self.set_rules(0, 60)
        self.assertTrue(self.post('m', 1000).isdigit())
        self.assertEqual(self.post('m', 1059), 'Ignoring duplicate')
        self.assertTrue(self.post('m', 1061).isdigit())
        self.assertTrue(self.post('m', 1000, address='2').isdigit())

    def test_count_window(self):
        self.set_rules(2, 0)
        self.post('m', 1)
        self.post('a', 2)
        self.assertEqual(self.post('m', 3), 'Ignoring duplicate')
        self.post('b', 4)
        self.assertTrue(self.post('m', 5).isdigit())  # 'm' not in last 2

    def test_both_windows(self):
        self.set_rules(10, 60)
        self.post('m', 1000)
        self.assertEqual(self.post('m', 1030), 'Ignoring duplicate')
        self.assertTrue(self.post('m', 2000).isdigit())

    def test_no_window_means_any_earlier_message(self):
        self.set_rules(0, 0)
        self.post('m', 1)
        self.assertEqual(self.post('m', 10 ** 9), 'Ignoring duplicate')

    def test_filtering_off(self):
        self.set_rules(10, 60, enabled=False)
        self.post('m', 1000)
        self.assertTrue(self.post('m', 1000).isdigit())


class ReadTests(ApiTestCase):

    def setUp(self):
        super().setUp()
        self.wild = Capcode.objects.create(address='12345__', alias='Wild',
                                           agency='WILD')
        for i, (address, text) in enumerate([
                ('1234567', 'Structure fire Main St'),
                ('1234599', 'Grass fire, Smith Rd'),
                ('7654321', 'Unknown pager'),
                ('1234567', 'Second fire call')], start=1):
            self.post_message({'address': address, 'message': text,
                               'datetime': 1000 + i, 'source': 'RX1'})

    def ids(self, path, **headers):
        data = self.client.get(path, headers=headers).json()
        return [m['id'] for m in data['messages']]

    def test_limit_and_page_parsing(self):
        for limit in ('0', '-5', 'abc', '1000', ''):
            data = self.client.get('/api/messages?limit=' + limit).json()
            self.assertEqual(data['init']['limit'], 20, limit)
        data = self.client.get('/api/messages?limit=1&page=2abc').json()
        self.assertEqual((data['init']['currentPage'],
                          [m['id'] for m in data['messages']]), (1, [3]))

    def test_since_id(self):
        self.assertEqual(self.ids('/api/messages?since_id=2'), [4, 3])
        self.assertEqual(self.client.get('/api/messages?since_id=4').json(),
                         {'init': {}, 'messages': []})
        # Invalid since_id is ignored (additive parameter).
        self.assertEqual(self.ids('/api/messages?since_id=x'), [4, 3, 2, 1])

    def test_detail_bad_id(self):
        for path in ('/api/messages/abc', '/api/messages/-1',
                     '/api/messages/99999'):
            self.assertEqual(self.client.get(path).json(), [], path)

    def test_hidecapcode_and_keys(self):
        settings_store.set_value('messages.HideCapcode', True)
        anon = self.client.get('/api/messages/1').json()
        self.assertNotIn('address', anon[0])
        keyed = self.client.get('/api/messages/1',
                                headers={'apikey': ADMIN_KEY}).json()
        self.assertEqual(keyed[0]['address'], '1234567')

    def test_search_is_safe_for_any_input(self):
        for q in ('"', 'AND', 'NEAR(', 'message:', '*', '(', 'a OR',
                  "'; DROP TABLE messages; --", '\x00'):
            resp = self.client.get('/api/messageSearch', {'q': q})
            self.assertEqual(resp.status_code, 200, q)
        self.assertEqual(Message.objects.count(), 4)

    def test_search_words_prefix_and_alias(self):
        self.assertEqual(self.ids('/api/messageSearch?q=fire'), [4, 2, 1])
        self.assertEqual(self.ids('/api/messageSearch?q=fire%20smith'), [2])
        self.assertEqual(self.ids('/api/messageSearch?q=Struct*'), [1])
        self.assertEqual(self.ids('/api/messageSearch?q=Wild'), [2])

    def test_search_filters_combine_with_and(self):
        path = '/api/messageSearch?address=1234567&agency=FIRE'
        self.assertEqual(self.ids(path), [4, 1])
        path = '/api/messageSearch?address=RX1&agency=WILD'
        self.assertEqual(self.ids(path), [2])

    def test_search_finds_renamed_alias(self):
        self.fire.alias = 'Fire and Rescue'
        self.fire.save()
        self.assertEqual(self.ids('/api/messageSearch?q=Rescue'), [4, 1])


class CapcodeApiTests(ApiTestCase):

    headers = {'apikey': ADMIN_KEY}

    def post_capcode(self, body):
        return self.client.post('/api/capcodes', json.dumps(body),
                                content_type='application/json',
                                headers=self.headers)

    def test_create_update_and_errors(self):
        new_id = int(self.post_capcode({'address': '9', 'alias': 'Nine',
                                        'pluginconf': '{"Gotify": {}}'})
                     .content)
        cap = Capcode.objects.get(id=new_id)
        self.assertEqual((cap.icon, cap.color, cap.agency, cap.pluginconf),
                         ('question', 'black', None, {'Gotify': {}}))
        resp = self.post_capcode({'id': new_id, 'address': '9',
                                  'alias': 'Nine B', 'ignore': '1'})
        self.assertEqual(resp.status_code, 200)
        cap.refresh_from_db()
        self.assertEqual((cap.alias, cap.ignore), ('Nine B', True))
        self.assertEqual(self.post_capcode({'id': 999, 'address': '9',
                                            'alias': 'x'}).status_code, 404)
        self.assertEqual(self.post_capcode({'id': 'x', 'address': '9',
                                            'alias': 'x'}).status_code, 400)
        self.assertEqual(self.post_capcode({'address': '9'}).status_code,
                         500)
        self.assertEqual(self.post_capcode({'address': '9', 'alias': 'x',
                                            'pluginconf': '[1]'})
                         .status_code, 400)

    def test_refresh_links_most_specific(self):
        Message.objects.create(address='1234567', message='a', source='s')
        Message.objects.create(address='1234599', message='b', source='s')
        Message.objects.create(address='9999999', message='c', source='s')
        wild = Capcode.objects.create(address='12345__', alias='Wild')
        resp = self.client.post('/api/capcodeRefresh', headers=self.headers)
        self.assertEqual(resp.json(), {'status': 'ok'})
        links = dict(Message.objects.values_list('message', 'alias_id'))
        self.assertEqual(links, {'a': self.fire.id, 'b': wild.id, 'c': None})

    def test_export_quotes_csv(self):
        Capcode.objects.create(address='2', alias='Smith, "Bob"',
                               pluginconf={'A': 1, 'B': 2})
        data = self.client.post('/api/capcodeExport',
                                headers=self.headers).json()['data']
        self.assertIn('2,"Smith, ""Bob""",null,null,null,'
                      '"{""A"": 1, ""B"": 2}",0', data)
