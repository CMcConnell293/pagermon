"""Tests for pagermon_reader.py. Run: python3 -m unittest discover reader"""

import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import pagermon_reader as reader  # noqa: E402

DATA = os.path.join(HERE, 'data')
NOW = 1796700000


class GoldenTests(unittest.TestCase):
    """The parser must post what legacy reader.js posted."""

    @classmethod
    def setUpClass(cls):
        cls.old_tz = os.environ.get('TZ')
        os.environ['TZ'] = 'Australia/Sydney'  # As the golden run.
        time.tzset()

    @classmethod
    def tearDownClass(cls):
        if cls.old_tz is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = cls.old_tz
        time.tzset()

    def test_golden(self):
        with open(os.path.join(DATA, 'legacy_golden.json'),
                  encoding='utf-8') as handle:
            golden = json.load(handle)['posts']
        parser = reader.Parser(identifier='GOLD')
        pages = []
        with open(os.path.join(DATA, 'multimon_sample.txt'),
                  encoding='utf-8') as handle:
            for line in handle:
                page = parser.parse(line.rstrip('\n'), now=NOW)
                if page:
                    pages.append(page)
        expected = []
        for post in golden:
            post = dict(post)
            post['datetime'] = post['datetime'] or NOW
            expected.append(post)
        self.assertEqual(pages, expected)

    def test_options(self):
        line = ('POCSAG1200: Address: 1511024  Function: 2  Alpha:   '
                '08 December 2026 10:15:30 PAGE')
        page = reader.Parser(send_function_code=True,
                             use_timestamp=False).parse(line, now=NOW)
        self.assertEqual(page['address'], '15110242')
        self.assertEqual(page['datetime'], NOW)
        self.assertTrue(page['message'].startswith('08 December 2026'))

    def test_drop_garbled(self):
        def text(alpha, **options):
            page = reader.Parser(**options).parse(
                'POCSAG512: Address: 1440168  Function: 0  Alpha:   '
                + alpha, now=NOW)
            return page and page['message']

        noise = ('WHC<DEL><DEL><DEL><DEL><DEL>', '#<FF>', '<BS><ETX>', '24',
                 '24 Decem', '24 Decem"<BEL>@"2026 11:',
                 '24 December 2026 11:2', 'Eq<EOT>"<NUL>',
                 '-<CR>+k<FF>MK<FF>,n<FF>Mmm-L<FF><CR>L,<ETB><NUL>',
                 '+dA<NAK>R`<NAK>rp<LF>1X"<SO>')
        for alpha in noise:
            self.assertIsNone(text(alpha, drop_garbled=True), alpha)
        real = {
            'BIGGA DAILY TEST 10:05': 'BIGGA DAILY TEST 10:05',
            'QUEANBEYAN DAILY TEST 10:01<EOT>':
                'QUEANBEYAN DAILY TEST 10:01',
            '24 December 2026 09:30:49 Pager Test<NUL><NUL><NUL>':
                'Pager Test',
            '09:57:14 FSCMDB - 26-139<DC3>': '09:57:14 FSCMDB - 26-139',
            'RFS DAILY P': 'RFS DAILY P',
            '24 December 2026 09:44:29 SHDO - 26-139351 - Grass - '
            'EXETER (NSW),2579 - [150.3010,-34.6065]<NUL>':
                'SHDO - 26-139351 - Grass - EXETER (NSW),2579 - '
                '[150.3010,-34.6065]'}
        for alpha, expected in real.items():
            self.assertEqual(text(alpha, drop_garbled=True), expected)
        # Off by default: as legacy.
        self.assertEqual(text('24 Decem'), '24 Decem')
        self.assertEqual(text('AB<DC3>CD<EOT>'), 'AB<DC3>CD')

    def test_bad_lines_do_not_crash(self):
        parser = reader.Parser()
        for line in ('POCSAG512: Address: 123', 'FLEX: no address',
                     'FLEX|x|y', 'POCSAG512: Address: 1234567  Function: '
                     '0  Alpha:   <NUL><EOT>', '', '\x00\xff',
                     'POCSAG1200: Address: 1  Function: 0  Alpha: '
                     '31 Foo 2026 25:99:99 bad stamp'):
            self.assertIsNone(parser.parse(line, now=NOW), line)


class Capture(object):

    def __init__(self, statuses):
        self.statuses = list(statuses)  # (code, body); last one repeats
        self.posts = []
        capture = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                capture.posts.append(
                    (dict(urllib.parse.parse_qsl(body.decode())),
                     self.headers.get('apikey')))
                code, text = capture.statuses[0]
                if len(capture.statuses) > 1:
                    capture.statuses.pop(0)
                self.send_response(code)
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, *args):
                pass

        self.httpd = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d/' % self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever,
                         daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class SpoolTests(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.spool = reader.Spool(os.path.join(self.dir, 'spool'))
        self.old_backoff = reader.BACKOFF_MAX
        reader.BACKOFF_MAX = 1

    def tearDown(self):
        reader.BACKOFF_MAX = self.old_backoff

    def run_until(self, capture, condition, limit=10):
        sender = reader.Sender(capture.url, 'key-1')
        stop = threading.Event()
        thread = threading.Thread(target=reader.run_sender,
                                  args=(self.spool, sender, stop, 0.05))
        thread.start()
        deadline = time.time() + limit
        while not condition() and time.time() < deadline:
            time.sleep(0.05)
        stop.set()
        thread.join()
        capture.close()

    def page(self, n):
        return {'address': '%07d' % n, 'message': 'm%d' % n,
                'datetime': NOW, 'source': 'T'}

    def test_order_and_delete(self):
        for n in range(5):
            self.spool.put(self.page(n))
        capture = Capture([(200, '1')])
        self.run_until(capture, lambda: not self.spool.pending())
        self.assertEqual([p[0]['message'] for p in capture.posts],
                         ['m0', 'm1', 'm2', 'm3', 'm4'])
        self.assertEqual(capture.posts[0][1], 'key-1')

    def test_retry_keeps_order(self):
        self.spool.put(self.page(1))
        self.spool.put(self.page(2))
        capture = Capture([(503, 'busy'), (502, 'x'), (200, '1')])
        self.run_until(capture, lambda: not self.spool.pending())
        self.assertEqual([p[0]['message'] for p in capture.posts],
                         ['m1', 'm1', 'm1', 'm2'])

    def test_permanent_errors_go_to_failed(self):
        self.spool.put(self.page(1))
        self.spool.put(self.page(2))
        self.spool.put(self.page(3))
        capture = Capture([
            (401, '{"error": "x"}'),
            (500, '{"message": "Error - address or message missing"}'),
            (200, '1')])
        self.run_until(capture, lambda: not self.spool.pending())
        self.assertEqual(len(os.listdir(self.spool.failed_dir)), 2)
        self.assertEqual(len(capture.posts), 3)

    def test_server_down_keeps_pages(self):
        self.spool.put(self.page(1))
        sender = reader.Sender('http://127.0.0.1:9', 'k', timeout=1)
        stop = threading.Event()
        thread = threading.Thread(target=reader.run_sender,
                                  args=(self.spool, sender, stop, 0.05))
        thread.start()
        time.sleep(1.5)
        stop.set()
        thread.join()
        self.assertEqual(len(self.spool.pending()), 1)
        # A new Spool (reader restart) sees the page.
        self.assertEqual(len(reader.Spool(self.spool.dir).pending()), 1)

    def test_spool_is_private(self):
        self.assertEqual(os.stat(self.spool.dir).st_mode & 0o777, 0o700)

    def test_bad_hostname(self):
        for url in ('file:///etc/passwd', 'ftp://x', '127.0.0.1:3000', ''):
            with self.assertRaises(ValueError):
                reader.Sender(url, 'k')


class PipelineTests(unittest.TestCase):
    """reader.sh with fake rtl_fm, sox and multimon-ng."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.bin = os.path.join(self.dir, 'bin')
        os.mkdir(self.bin)
        # Only these commands exist for reader.sh (so sox can be missing).
        for name in ('sh', 'cat', 'dirname', 'sed'):
            os.symlink(shutil.which(name), os.path.join(self.bin, name))
        os.symlink(sys.executable, os.path.join(self.bin, 'python3'))
        self.fake('rtl_fm', 'cat "$PAGES"')
        self.fake('multimon-ng', 'cat')
        self.config = os.path.join(self.dir, 'config.json')
        with open(self.config, 'w', encoding='utf-8') as handle:
            json.dump({'hostname': 'http://127.0.0.1:9', 'apikey': 'k',
                       'identifier': 'T'}, handle)
        self.pages = os.path.join(self.dir, 'pages')
        with open(self.pages, 'w', encoding='utf-8') as handle:
            handle.write('POCSAG512: Address: 1234567  Function: 0  '
                         'Alpha:   RAW PAGE\n')

    def fake(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('#!/bin/sh\necho "$@" > "%s.args"\n%s\n'
                         % (os.path.join(self.dir, name), body))
        os.chmod(path, 0o755)

    def args(self, name):
        path = os.path.join(self.dir, name + '.args')
        if not os.path.exists(path):
            return None
        with open(path, encoding='utf-8') as handle:
            return handle.read().strip()

    def run_reader(self, **env):
        spool = os.path.join(self.dir, 'spool')
        env.update(PATH=self.bin, PAGES=self.pages)
        result = subprocess.run(
            [os.path.join(self.bin, 'sh'),
             os.path.join(os.path.dirname(HERE), 'reader.sh'),
             '--config', self.config, '--spool-dir', spool,
             '--drain-seconds', '0'],
            env=env, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=30, check=False)
        texts = []
        if os.path.isdir(spool):
            pages = reader.Spool(spool)
            texts = [pages.read(name)['message'] for name in pages.pending()]
            shutil.rmtree(spool)
        return result, texts

    def test_no_filter_by_default(self):
        self.fake('sox', 'sed s/RAW/FILTERED/')
        for env in ({}, {'PAGERMON_LOWPASS': ''}):
            result, texts = self.run_reader(**env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(texts, ['RAW PAGE'])
            self.assertIsNone(self.args('sox'))
        self.assertEqual(self.args('rtl_fm'),
                         '-E dc -F 0 -l 15 -A fast -f 148.5875M -s22050 -')
        self.assertEqual(self.args('multimon-ng'),
                         '-q -b1 -c -a POCSAG512 -a POCSAG1200 -f alpha '
                         '-t raw /dev/stdin')

    def test_filter(self):
        self.fake('sox', 'sed s/RAW/FILTERED/')
        result, texts = self.run_reader(PAGERMON_LOWPASS='600')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(texts, ['FILTERED PAGE'])
        self.assertTrue(self.args('sox').endswith(' lowpass 600'))

    def test_limit(self):
        self.fake('sox', 'cat')
        result, _ = self.run_reader(PAGERMON_LOWPASS='300',
                                    PAGERMON_LIMIT='20')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.args('sox').endswith(' gain 20 lowpass 300'))

    def test_bad_limit(self):
        self.fake('sox', 'cat')
        for env in ({'PAGERMON_LIMIT': '20'},
                    {'PAGERMON_LIMIT': '-5', 'PAGERMON_LOWPASS': '300'},
                    {'PAGERMON_LIMIT': '20 vol 2', 'PAGERMON_LOWPASS': '300'},
                    {'PAGERMON_LIMIT': '0', 'PAGERMON_LOWPASS': '300'}):
            result, _ = self.run_reader(**env)
            self.assertEqual(result.returncode, 1, env)
            self.assertIn('PAGERMON_LIMIT', result.stderr)
            self.assertIsNone(self.args('rtl_fm'))

    def test_filter_without_sox(self):
        result, texts = self.run_reader(PAGERMON_LOWPASS='600')
        self.assertEqual(result.returncode, 1)
        self.assertIn('needs sox', result.stderr)
        self.assertEqual(texts, [])
        self.assertIsNone(self.args('rtl_fm'))

    def test_bad_filter_value(self):
        self.fake('sox', 'cat')
        for value in ('abc', '0', '-5', '600 gain 9', '11025', '9' * 30):
            result, _ = self.run_reader(PAGERMON_LOWPASS=value)
            self.assertEqual(result.returncode, 1, value)
            self.assertIn('PAGERMON_LOWPASS', result.stderr)
            self.assertIsNone(self.args('rtl_fm'))


if __name__ == '__main__':
    unittest.main()
