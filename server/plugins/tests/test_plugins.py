import json
import os
import re
import tempfile
import threading
import time
import urllib.parse
from unittest import mock

from django.test import Client, TestCase, override_settings

from accounts.models import ApiKey
from paging import settings_store
from paging.models import Capcode, Message
from plugins import after, before, http, runner
from plugins.base import PluginError
from plugins.jsregex import compile_js, replace_first
from plugins.tests.helpers import CaptureServer, SyncExecutor

KEY = 'plugin-test-key-0123456789abcdefghij'


class JsRegexTests(TestCase):

    def test_named_groups_and_backrefs(self):
        regex = compile_js(r'(?<num>\d+)-\k<num>')
        self.assertEqual(regex.search('x 12-12').group('num'), '12')
        # Lookbehind is not a named group.
        self.assertEqual(compile_js(r'(?<=a)b').search('ab').group(0), 'b')

    def test_replace_first_only_like_js(self):
        self.assertEqual(replace_first('a', 'b', 'aaa'), 'baa')

    def test_replacement_tokens(self):
        self.assertEqual(replace_first(r'(\w+) (\w+)', '$2 $1', 'hi you'),
                         'you hi')
        self.assertEqual(replace_first('x', '[$&]', 'axb'), 'a[x]b')
        self.assertEqual(replace_first('x', '$$5', 'x'), '$5')
        self.assertEqual(replace_first(r'(?<w>x)', '<$<w>>', 'x'), '<x>')
        self.assertEqual(replace_first('x', r'a\b', 'x'), r'a\b')


class PluginTestCase(TestCase):

    def setUp(self):
        runner.set_executor(SyncExecutor())
        self.addCleanup(runner.set_executor, None)
        self.server = CaptureServer()
        self.addCleanup(self.server.close)
        ApiKey.objects.add_existing_key('t', 'admin', KEY)
        self.fire = Capcode.objects.create(
            address='1234567', alias='Fire Brigade', agency='FIRE',
            color='red', pluginconf={})
        self.client = Client()

    def enable(self, name, **config):
        plugins = settings_store.get('plugins')
        plugins[name] = dict(config, enable=True)
        settings_store.set_value('plugins', plugins)

    def alias(self, name, **conf):
        self.fire.pluginconf[name] = dict(conf, enable=True)
        self.fire.save()

    def post(self, message='Structure fire', address='1234567', **extra):
        payload = dict({'address': address, 'message': message,
                        'datetime': 1700000000, 'source': 'RX'}, **extra)
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post('/api/messages', json.dumps(payload),
                                    content_type='application/json',
                                    headers={'apikey': KEY})
        return resp.content.decode()


class BeforePluginTests(PluginTestCase):

    def test_filter_rules(self):
        self.enable('Filter', ignoreMessage='^TEST', ignoreAddress='^999',
                    ignoreallbutAddress='^(123|999)')
        self.assertEqual(self.post('TEST page'), 'Ignoring filtered')
        self.assertEqual(self.post('real', address='9991111'),
                         'Ignoring filtered')
        self.assertEqual(self.post('real', address='5550000'),
                         'Ignoring filtered')
        self.assertTrue(self.post('real page').isdigit())

    def test_bad_regex_does_not_lose_messages(self):
        self.enable('Filter', ignoreMessage='([')
        with self.assertLogs('plugins', 'ERROR'):
            self.assertTrue(self.post('page').isdigit())

    def test_regex_replace_runs_after_filter(self):
        self.enable('RegexReplace', regexReplaceMatchRegex='FIRE',
                    regexReplaceString='DROP')
        self.enable('Filter', ignoreMessage='DROP')
        new_id = self.post('FIRE call FIRE')
        self.assertTrue(new_id.isdigit())
        self.assertEqual(Message.objects.get(id=new_id).message,
                         'DROP call FIRE')

    def test_duplicate_check_uses_text_after_regex_replace(self):
        """D24. Multiple transmitters send one page with a new leading
        sequence number ("58 SWRUGBY7 - 26-137577 - ...", then "59 ...").
        A RegexReplace rule removes the number, and the duplicate check
        must compare the changed text, so the after plugins get one copy.
        """
        self.enable('RegexReplace',
                    regexReplaceMatchRegex=r'^\d+ (?=\S+ - \d{2}-\d{6} - )',
                    regexReplaceString='')
        self.enable('SimpleWebhook', URL=self.server.url, filterMode='2',
                    sendMessage=True)
        body = 'SWRUGBY7 - 26-137577 - Backyard fire'
        new_id = self.post('58 ' + body)
        self.assertTrue(new_id.isdigit())
        self.assertEqual(self.post('59 ' + body), 'Ignoring duplicate')
        self.assertEqual(Message.objects.get(id=new_id).message, body)
        self.assertEqual(len(self.server.requests), 1)
        # Other capcodes and pages the rule does not match are kept.
        self.assertTrue(self.post('65 SWTAYFL7 - 26-137577 - Backyard fire',
                                  address='7654321').isdigit())
        for text in ('48 STN - MORTDALE', '49 STN - MORTDALE'):
            new_id = self.post(text)
            self.assertTrue(new_id.isdigit())
            self.assertEqual(Message.objects.get(id=new_id).message, text)
        self.assertEqual(len(self.server.requests), 4)

    def test_message_repeat_forwards_after_commit(self):
        self.enable('MessageRepeat', repeatURI=self.server.url + '/api/x',
                    repeatAPIKEY='remote-key', repeatUUID='me')
        self.post('page one')
        self.assertEqual(self.server.json(),
                         {'address': '1234567', 'message': 'page one',
                          'source': 'RX', 'datetime': 1700000000,
                          'UUID': 'me'})
        headers = {k.lower(): v for k, v in
                   self.server.requests[-1]['headers'].items()}
        self.assertEqual(headers['apikey'], 'remote-key')
        # A duplicate is not stored, so it is not forwarded (legacy did).
        self.assertEqual(self.post('page one'), 'Ignoring duplicate')
        self.assertEqual(len(self.server.requests), 1)

    def test_message_repeat_loop(self):
        self.enable('MessageRepeat', repeatURI=self.server.url,
                    repeatUUID='me')
        self.assertEqual(self.post('loop', UUID='me'), 'Ignoring filtered')
        self.assertEqual(self.server.requests, [])

    def test_message_repeat_only_source(self):
        self.enable('MessageRepeat', repeatURI=self.server.url,
                    repeatUUID='me', repeatSource=' Own RX ')
        # Other sources are stored, but not forwarded.
        for source in ('Friend', 'own rx', 'Own RX 2', ''):
            self.assertTrue(
                self.post('from %r' % source, source=source).isdigit())
        self.assertEqual(self.server.requests, [])
        self.assertTrue(self.post('own page', source='Own RX').isdigit())
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(self.server.json()['message'], 'own page')

    def test_message_repeat_only_source_own_page_returns(self):
        """Two servers repeat to each other. The other server keeps the
        source and sets its own UUID. With no duplicate filter, our page
        must be stored, but not forwarded again."""
        settings_store.set_value('messages.duplicateFiltering', False)
        self.enable('MessageRepeat', repeatURI=self.server.url,
                    repeatUUID='me', repeatSource='Own RX')
        self.post('own page', source='Own RX')
        self.assertTrue(self.post('own page', source='Own RX',
                                  UUID='friend').isdigit())
        self.assertEqual(len(self.server.requests), 1)

    def test_message_repeat_empty_source_forwards_all(self):
        self.enable('MessageRepeat', repeatURI=self.server.url,
                    repeatUUID='me', repeatSource='  ')
        self.post('one', source='Own RX')
        self.post('two', source='Friend', UUID='friend')
        self.assertEqual(len(self.server.requests), 2)

    def wait_for_requests(self, count, timeout=5):
        end = time.monotonic() + timeout
        while len(self.server.requests) < count and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(len(self.server.requests), count)

    def test_message_repeat_delay(self):
        self.enable('MessageRepeat', repeatURI=self.server.url,
                    repeatUUID='me', repeatDelay=' 0.3 ')
        start = time.monotonic()
        self.post(message='late', datetime=1700000000)
        self.assertLess(time.monotonic() - start, 0.3)
        self.assertEqual(self.server.requests, [])
        self.wait_for_requests(1)
        self.assertGreaterEqual(time.monotonic() - start, 0.3)
        # The page keeps its own time; only the send is late.
        self.assertEqual(self.server.json()['datetime'], 1700000000)

    def test_message_repeat_delay_does_not_hold_other_plugins(self):
        self.enable('MessageRepeat', repeatURI=self.server.url + '/repeat',
                    repeatUUID='me', repeatDelay='0.3')
        calls = []
        slow = [('Other', calls.append, 0)] * 10
        with mock.patch.object(threading, 'Timer') as timer:
            ident = self.post(message='x')
            runner.after_commit(int(ident), slow)
        self.assertEqual(timer.call_count, 1)
        self.assertEqual(len(calls), 10)
        runner._pending.release()   # the mocked timer never runs its job

    def test_message_repeat_delay_values(self):
        for value, expected in ((None, 0), ('', 0), ('0', 0), ('2', 2),
                                (2, 2), ('1.5', 1.5), ('99', 30)):
            self.assertEqual(before._repeat_delay(value), expected)
        for value in ('abc', '-1', 'nan', 'inf', '2s'):
            with self.assertLogs('plugins', 'ERROR'):
                self.assertEqual(before._repeat_delay(value), 0)


class WebhookTests(PluginTestCase):

    def test_simple_webhook_filter_modes(self):
        self.enable('SimpleWebhook', URL=self.server.url,
                    filterMode={'value': '1', 'text': 'Defined aliases'},
                    sendMessage=True, sendAlias=True)
        self.post('known')
        self.post('unknown', address='7777777')
        self.assertEqual([r['body'] for r in self.server.requests],
                         [b'{"message": "known", "alias": "Fire Brigade"}'])

    def test_simple_webhook_per_alias(self):
        self.enable('SimpleWebhook', URL=self.server.url, filterMode='0',
                    sendAddress=True)
        self.post('not enabled')
        self.alias('SimpleWebhook')
        self.post('enabled')
        self.assertEqual(len(self.server.requests), 1)

    def test_advanced_webhook_escapes_json(self):
        self.enable('AdvancedWebhook', URL=self.server.url, filterMode='2',
                    contentType='application/json',
                    contentTemplate='{"t": "/message/", "a": "/agency/", '
                                    '"again": "/message/"}')
        hostile = 'He said "hi", \\ "extra": 1'
        self.post(hostile)
        self.assertEqual(self.server.json(),
                         {'t': hostile, 'a': 'FIRE', 'again': hostile})

    def test_advanced_webhook_markers_in_values(self):
        out = after.AdvancedWebhook.render(
            '/message/ /agency/', {'message': '/agency/', 'agency': 'FIRE'},
            'text/plain')
        self.assertEqual(out, '/agency/ FIRE')

    def test_advanced_webhook_plain_text(self):
        self.enable('AdvancedWebhook', URL=self.server.url, filterMode='2',
                    contentType='text/plain', contentTemplate='/address/: '
                                                              '/message/')
        self.post('a "b"')
        req = self.server.requests[-1]
        self.assertEqual(req['body'], b'1234567: a "b"')
        self.assertEqual(req['headers']['Content-Type'], 'text/plain')

    def test_url_scheme_is_checked(self):
        for url in ('file:///etc/passwd', 'ftp://x/y', 'javascript:x', ''):
            with self.assertRaises(PluginError):
                http.post_json(url, {})

    def test_http_error_is_plugin_error(self):
        self.server.status = 500
        with self.assertRaises(PluginError):
            http.post_json(self.server.url, {})


class NotifyTests(PluginTestCase):

    def test_gotify(self):
        self.enable('Gotify', URL=self.server.url, APIKey='gk')
        self.alias('Gotify', priority='7')
        self.post('page')
        req = self.server.requests[-1]
        self.assertEqual(req['path'], '/message')
        self.assertEqual(req['headers']['X-Gotify-Key'], 'gk')
        self.assertEqual(self.server.json(), {'title': 'FIRE - Fire Brigade',
                                              'message': 'page',
                                              'priority': 7})
        self.assertEqual(after.Gotify.url({'URL': 'example.org',
                                           'port': '8080'}),
                         'https://example.org:8080/message')

    def test_pushover_emergency(self):
        self.enable('Pushover', pushAPIKEY='app')
        self.alias('Pushover', group='userkey',
                   priority={'value': '2', 'text': 'Emergency'},
                   sound={'value': 'siren', 'text': 'Siren'})
        with mock.patch.object(after.Pushover, 'api_url', self.server.url):
            self.post('page')
        fields = dict(urllib.parse.parse_qsl(
            self.server.requests[-1]['body'].decode()))
        self.assertEqual(fields, {
            'token': 'app', 'user': 'userkey', 'message': 'page',
            'title': 'FIRE - Fire Brigade', 'priority': '2',
            'sound': 'siren', 'retry': '60', 'expire': '240'})

    def test_telegram_markdown_is_escaped(self):
        self.enable('Telegram', teleAPIKEY='123:abc')
        self.alias('Telegram', chat='-100')
        with mock.patch.object(after.Telegram, 'api_base', self.server.url):
            self.post('a*b_c [x] `y`')
        self.assertEqual(self.server.requests[-1]['path'],
                         '/bot123:abc/sendMessage')
        self.assertEqual(self.server.json()['text'],
                         '*FIRE - Fire Brigade*\n'
                         'Message: a\\*b\\_c \\[x] \\`y\\`')

    def test_telegram_bad_token_not_put_in_url(self):
        self.enable('Telegram', teleAPIKEY='x/../../evil')
        self.alias('Telegram', chat='1')
        with mock.patch.object(after.Telegram, 'api_base', self.server.url):
            with self.assertLogs('plugins', 'ERROR'):
                self.post('page')
        self.assertEqual(self.server.requests, [])

    def test_discord(self):
        self.alias('Discord', webhook=self.server.url + '/api/webhooks/1/t')
        self.enable('Discord')
        self.post('page')
        embed = self.server.json()['embeds'][0]
        self.assertEqual((embed['title'], embed['description'],
                          embed['color']),
                         ('**FIRE - Fire Brigade**', 'page', 0xFF0000))
        self.assertEqual(after.colour_int('#00ff7f'), 0x00FF7F)
        self.assertIsNone(after.colour_int('notacolour'))

    def test_slack_escape_and_error(self):
        self.enable('Slack', bottoken='xoxb-1')
        self.alias('Slack', channel='#fire')
        with mock.patch.object(after.Slack, 'api_url', self.server.url):
            self.post('<!channel> & <b>')
            self.assertEqual(self.server.json()['text'],
                             '*FIRE - Fire Brigade*\n'
                             'Message: &lt;!channel&gt; &amp; &lt;b&gt;')
            self.assertEqual(
                self.server.requests[-1]['headers']['Authorization'],
                'Bearer xoxb-1')
            self.server.reply = b'{"ok": false, "error": "not_in_channel"}'
            with self.assertLogs('plugins', 'ERROR') as logs:
                self.post('second page')
        self.assertIn('not_in_channel', ' '.join(logs.output))


class FakeSMTP(object):
    sent = []

    def __init__(self, host, port, timeout=None, context=None):
        self.args = (host, port)
        self.tls = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        pass

    def has_extn(self, name):
        return name == 'starttls'

    def starttls(self, context=None):
        self.tls = True
        self.context = context

    def login(self, user, password):
        self.login_args = (user, password)

    def send_message(self, msg):
        FakeSMTP.sent.append((self, msg))


class SmtpTests(PluginTestCase):

    def setUp(self):
        super().setUp()
        FakeSMTP.sent = []

    def test_mail_is_escaped_and_uses_starttls(self):
        self.enable('SMTP', server='relay', port='587', username='u',
                    password='p', mailFrom='pager@example.com',
                    mailFromName='Pager')
        self.alias('SMTP', mailto='a@example.com, b@example.com')
        with mock.patch('plugins.after.smtplib.SMTP', FakeSMTP):
            self.post('<script>x</script>')
        client, msg = FakeSMTP.sent[-1]
        self.assertEqual(client.args, ('relay', 587))
        self.assertTrue(client.tls)
        self.assertEqual(client.context.verify_mode.name, 'CERT_REQUIRED')
        self.assertEqual(client.login_args, ('u', 'p'))
        self.assertEqual(msg['To'], 'a@example.com, b@example.com')
        html_part = msg.get_body(('html',)).get_content()
        self.assertIn('&lt;script&gt;', html_part)
        self.assertNotIn('<script>', html_part)

    def test_header_injection_is_removed(self):
        self.fire.alias = 'Fire\r\nBcc: evil@example.com'
        self.fire.save()
        msg = after.SMTP.build({'agency': 'FIRE', 'alias': self.fire.alias,
                                'address': '1', 'message': 'm'},
                               {}, ['a@example.com'])
        self.assertNotIn('Bcc', msg.keys())
        self.assertEqual(msg['Subject'], 'FIRE - Fire Bcc: evil@example.com')

    def test_allow_invalid_cert(self):
        self.enable('SMTP', server='relay', allowInvalidCert=True)
        self.alias('SMTP', mailto='a@example.com')
        with mock.patch('plugins.after.smtplib.SMTP', FakeSMTP):
            self.post('page')
        client, _msg = FakeSMTP.sent[-1]
        self.assertEqual(client.args, ('relay', 25))
        self.assertEqual(client.context.verify_mode.name, 'CERT_NONE')


class ShellTests(PluginTestCase):

    def setUp(self):
        super().setUp()
        self.data_dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.data_dir, 'scripts'))
        override = override_settings(DATA_DIR=self.data_dir)
        override.enable()
        self.addCleanup(override.disable)
        self.out = os.path.join(self.data_dir, 'out.txt')

    def script(self, alias_id, body):
        path = os.path.join(self.data_dir, 'scripts', '%d.sh' % alias_id)
        with open(path, 'w') as handle:
            handle.write(body)

    def test_args_and_stdin(self):
        self.script(self.fire.id,
                    'printf "%%s|%%s\\n" "$1" "$2" > %s\n'
                    'cat >> %s\n'
                    'echo >> %s\n'
                    'echo "secret=$PAGERMON_SECRET_KEY" >> %s\n'
                    % (self.out, self.out, self.out, self.out))
        self.enable('Shell')
        self.alias('Shell')
        with mock.patch.dict(os.environ, {'PAGERMON_SECRET_KEY': 'leak'}):
            self.post('$(touch /tmp/pwned); `id` "q"')
        lines = open(self.out).read().splitlines()
        self.assertEqual(lines[0],
                         '1234567|$(touch /tmp/pwned); `id` "q"')
        self.assertEqual(json.loads(lines[1])['message'],
                         '$(touch /tmp/pwned); `id` "q"')
        self.assertEqual(lines[2], 'secret=')
        self.assertFalse(os.path.exists('/tmp/pwned'))

    def test_override_and_missing_script(self):
        self.script(42, 'echo used42 > %s\n' % self.out)
        self.enable('Shell')
        self.alias('Shell', overrideAlias='42')
        self.post('page')
        self.assertEqual(open(self.out).read().strip(), 'used42')
        self.alias('Shell', overrideAlias='43')
        self.post('other page')  # No 43.sh: logged, nothing runs.

    def test_timeout_stops_children(self):
        pidfile = os.path.join(self.data_dir, 'child.pid')
        self.script(self.fire.id,
                    'sleep 30 &\necho $! > %s\nwait\n' % pidfile)
        self.enable('Shell')
        self.alias('Shell')
        with mock.patch.object(after, 'SHELL_TIMEOUT', 1):
            with self.assertLogs('plugins', 'ERROR') as logs:
                started = time.time()
                self.post('page')
        self.assertLess(time.time() - started, 5)
        self.assertIn('was stopped', ' '.join(logs.output))
        child = int(open(pidfile).read())
        time.sleep(0.2)
        self.assertFalse(_running(child))


def _running(pid):
    """True if pid runs. A zombie is stopped (it waits for init to reap
    it; in Docker, use an init process: compose `init: true`)."""
    try:
        with open('/proc/%d/status' % pid) as handle:
            return 'State:\tZ' not in handle.read()
    except FileNotFoundError:
        return False


class RunnerTests(PluginTestCase):

    def test_failure_does_not_stop_other_plugins(self):
        self.enable('SimpleWebhook', URL='file:///etc/passwd',
                    filterMode='2', sendMessage=True)
        self.enable('AdvancedWebhook', URL=self.server.url, filterMode='2',
                    contentType='text/plain', contentTemplate='/message/')
        with self.assertLogs('plugins', 'ERROR'):
            self.assertTrue(self.post('page').isdigit())
        self.assertEqual(self.server.requests[-1]['body'], b'page')

    def test_queue_is_bounded(self):
        class HoldExecutor(object):
            jobs = []

            def submit(self, fn, *args):
                self.jobs.append((fn, args))

        runner.set_executor(HoldExecutor())
        with mock.patch.object(runner, '_pending',
                               threading.BoundedSemaphore(1)):
            self.enable('SimpleWebhook', URL=self.server.url,
                        filterMode='2')
            self.enable('AdvancedWebhook', URL=self.server.url,
                        filterMode='2', contentType='text/plain',
                        contentTemplate='x')
            with self.assertLogs('plugins', 'ERROR') as logs:
                self.post('page')
        self.assertEqual(len(HoldExecutor.jobs), 1)
        self.assertTrue(any(re.search('queue full', line)
                            for line in logs.output))

    def test_disabled_plugin_does_not_run(self):
        self.enable('SimpleWebhook', URL=self.server.url, filterMode='2')
        plugins = settings_store.get('plugins')
        plugins['SimpleWebhook']['enable'] = False
        settings_store.set_value('plugins', plugins)
        self.post('page')
        self.assertEqual(self.server.requests, [])


class CopyTests(PluginTestCase):
    """Copies of after plugins: 'Name#n' keys (docs/PLUGINS.md)."""

    def set_plugins(self, plugins):
        settings_store.set_value('plugins', plugins)

    def test_split_key(self):
        self.assertEqual(runner.split_key('Telegram'), ('Telegram', None))
        self.assertEqual(runner.split_key('Telegram#2'), ('Telegram', 2))
        self.assertEqual(runner.split_key('SMTP#999'), ('SMTP', 999))
        for bad in ('Telegram#1', 'Telegram#0', 'Telegram#02',
                    'Telegram#1000', 'Telegram#x', 'Telegram#', '#2',
                    'Filter#2', 'MessageRepeat#2', 'Bogus#2',
                    'Telegram#2#3', 'Telegram #2', None, 2):
            self.assertIsNone(runner.split_key(bad), bad)
        self.assertTrue(runner.is_known_key('Filter'))
        self.assertFalse(runner.is_known_key('Telegram2'))
        self.assertEqual(runner.copy_title('Telegram#2', {'_label': 'VIC'}),
                         'Telegram #2 - VIC')
        self.assertEqual(runner.copy_title('Telegram#2'), 'Telegram #2')

    def test_copies_run_with_their_own_config(self):
        self.set_plugins({
            'AdvancedWebhook': {'enable': True, 'URL': self.server.url,
                                'filterMode': '2', 'contentType': 'text/plain',
                                'contentTemplate': 'one /message/'},
            'AdvancedWebhook#3': {'enable': True, 'URL': self.server.url,
                                  'filterMode': '2',
                                  'contentType': 'text/plain',
                                  'contentTemplate': 'three /message/'},
            'AdvancedWebhook#2': {'enable': True, 'URL': self.server.url,
                                  'filterMode': '2',
                                  'contentType': 'text/plain',
                                  'contentTemplate': 'two /message/'},
            'AdvancedWebhook#4': {'enable': False, 'URL': self.server.url},
        })
        self.post('page')
        # Default first, then copies by number; the disabled one not.
        self.assertEqual([r['body'] for r in self.server.requests],
                         [b'one page', b'two page', b'three page'])

    def test_alias_settings_are_per_copy(self):
        self.set_plugins({
            'SimpleWebhook': {'enable': True, 'URL': self.server.url,
                              'filterMode': '0', 'sendMessage': True},
            'SimpleWebhook#2': {'enable': True, 'URL': self.server.url,
                                'filterMode': '0', 'sendAddress': True},
        })
        self.alias('SimpleWebhook#2')
        self.post('page')
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(self.server.json(), {'address': '1234567'})

    def test_invalid_copy_keys_do_not_run(self):
        conf = {'enable': True, 'URL': self.server.url, 'filterMode': '2'}
        self.set_plugins({'SimpleWebhook#1': conf, 'SimpleWebhook2': conf,
                          'Filter#2': {'enable': True, 'regex1': '.*',
                                       'filterMode': 'in'},
                          'Bogus#2': conf})
        self.assertTrue(self.post('page').isdigit())
        self.assertEqual(self.server.requests, [])

    def test_failing_copy_is_logged_with_its_key(self):
        self.set_plugins({
            'SimpleWebhook#2': {'enable': True, 'URL': 'file:///etc/passwd',
                                'filterMode': '2'}})
        with self.assertLogs('plugins', 'ERROR') as logs:
            self.post('page')
        self.assertTrue(any('SimpleWebhook#2' in line
                            for line in logs.output))
