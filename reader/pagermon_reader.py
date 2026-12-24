#!/usr/bin/env python3
"""PagerMon reader: multimon-ng output -> PagerMon server.

Port of legacy client/reader.js (POCSAG and FLEX; EAS is removed, D10).
Python 3 standard library only.

Every page is first written to a spool directory, then sent. A page
stays in the spool until the server accepts it, so pages survive a
server outage or a reader restart. Pages are sent oldest first.

Usage:
    rtl_fm ... | multimon-ng ... | python3 pagermon_reader.py
    python3 pagermon_reader.py --config config/config.json \
        --spool-dir spool < multimon.log

Config (JSON, same keys as legacy client/config/config.json):
    hostname          Server URL, e.g. http://127.0.0.1:8000
    apikey            API key (an 'ingest' key is enough)
    identifier        Source name sent with each page
    sendFunctionCode  Add the POCSAG function code to the address
    useTimestamp      Use a time stamp found in the page (default true)
    dropGarbled       Skip unreadable POCSAG text (default false). Use it
                      with multimon-ng -p, which also prints noise.
"""

import argparse
import itertools
import json
import logging
import os
import re
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG = os.path.join(HERE, 'config', 'config.json')
DEFAULT_SPOOL = os.path.join(HERE, 'spool')
USER_AGENT = 'PagerMon reader.py'
POST_TIMEOUT = 10
BACKOFF_MAX = 300

log = logging.getLogger('pagermon_reader')

# Legacy reader.js expressions. re.ASCII: JS \w and \d are ASCII only.
_A = re.ASCII
POCSAG_RE = re.compile(r'POCSAG(\d+): Address: ', _A)
POCSAG_ADDRESS_RE = re.compile(r'POCSAG(\d+): Address:(.*?)Function', _A)
POCSAG_FUNCTION_RE = re.compile(
    r'POCSAG(\d+): Address:(.*?)Function: (\d)', _A)
ALPHA_RE = re.compile(r'Alpha:(.*?)$', _A)
NUMERIC_RE = re.compile(r'Numeric:(.*?)$', _A)
TEXT_STAMP_TEST = re.compile(r'\d{2} \w+ \d{4} \d{2}:\d{2}:\d{2}', _A)
TEXT_STAMP = re.compile(r'\d+ \w+ \d+ \d{2}:\d{2}:\d{2}', _A)
ISO_STAMP = re.compile(r'\d+-\d+-\d+ \d{2}:\d{2}:\d{2}', _A)
CONTROL_TOKEN = re.compile(r'<[A-Za-z]{3}>', _A)
# For dropGarbled: every control name of multimon-ng, also <EM> and <DC3>.
ANY_CONTROL = re.compile(r'<(?:[A-Z]{2,3}|DC[1-4])>', _A)
END_PADDING = re.compile(r'(?:<(?:NUL|EOT|ETX|ETB)>)+$', _A)
END_CONTROL = re.compile(r'(?:<(?:[A-Z]{2,3}|DC[1-4])>)+$', _A)
READABLE = re.compile(r'''[A-Za-z0-9 .,:;/()\[\]ÄÜ'&@#+=?!%*"_$-]''', _A)
# Only the start of a time stamp: '24', '24 Decem', '24 December 2026 11:'
CUT_STAMP = re.compile(r'\d{1,2}(?: [A-Z][a-z]*(?: [\d: ]*)?)?', _A)
FLEX_RE = re.compile(r'FLEX[:|]', _A)
FLEX_ADDRESS_RE = re.compile(r'FLEX[:|] ?.*?[\[|](\d*?)[\]| ]', _A)
FLEX_TEXT_STAMP = re.compile(
    r'FLEX[:|] ?\d{2} \w+ \d{4} \d{2}:\d{2}:\d{2}', _A)
FLEX_ISO_STAMP = re.compile(r'FLEX[:|] ?\d+-\d+-\d+ \d{2}:\d{2}:\d{2}', _A)
FLEX_TYPE_RE = re.compile(r'([ |]ALN[ |]|[ |]GPN[ |]|[ |]NUM[ |])', _A)
FLEX_MESSAGE_RE = re.compile(
    r'FLEX[:|].*[|\[][0-9 ]*[|\]] ?...[ |](.+)', _A)
FLEX_FRAGMENT = re.compile(r'[ |][0-9]{4}/[0-9]/F/.[ |]', _A)
FLEX_COMPLETE = re.compile(r'[ |][0-9]{4}/[0-9]/C/.[ |]', _A)
MONTHS = {name: number for number, name in enumerate(
    ['january', 'february', 'march', 'april', 'may', 'june', 'july',
     'august', 'september', 'october', 'november', 'december'], start=1)}


def _local_epoch(year, month, day, hour, minute, second):
    """Unix seconds for a local time (as moment.js did)."""
    return int(time.mktime((year, month, day, hour, minute, second,
                            0, 0, -1)))


def parse_text_stamp(text):
    """'08 December 2026 10:15:30' -> epoch, or None."""
    parts = text.split()
    try:
        day, month, year = int(parts[0]), MONTHS[parts[1].lower()], \
            int(parts[2])
        hour, minute, second = (int(x) for x in parts[3].split(':'))
        return _local_epoch(year, month, day, hour, minute, second)
    except (KeyError, ValueError, IndexError, OverflowError):
        return None


def parse_iso_stamp(text):
    """'2026-12-08 10:15:30' -> epoch, or None."""
    try:
        date_part, time_part = text.split(' ')
        year, month, day = (int(x) for x in date_part.split('-'))
        hour, minute, second = (int(x) for x in time_part.split(':'))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            return None
        return _local_epoch(year, month, day, hour, minute, second)
    except (ValueError, OverflowError):
        return None


def clean_text(text):
    """Remove <EOT>-style control names; legacy Ä/Ü -> [ ]."""
    return CONTROL_TOKEN.sub('', text).replace(
        'Ä', '[').replace('Ü', ']')


def is_garbled(text):
    """True for noise and for pieces with no usable text."""
    text = END_PADDING.sub('', text)
    controls = len(ANY_CONTROL.findall(text))
    plain = ANY_CONTROL.sub('', text)
    bad = controls + len(plain) - len(READABLE.findall(plain))
    if len(plain.strip()) < 4 or CUT_STAMP.fullmatch(plain.strip()):
        return True
    if bad > 0.15 * (controls + len(plain)):
        return True
    # A short piece that is damaged in the middle.
    return bool(len(plain) < 30 and
                ANY_CONTROL.search(END_CONTROL.sub('', text)))


class Parser(object):
    """Turns multimon-ng lines into pages (dicts for the server)."""

    def __init__(self, identifier='', send_function_code=False,
                 use_timestamp=True, drop_garbled=False):
        self.identifier = identifier
        self.send_function_code = send_function_code
        self.use_timestamp = use_timestamp
        self.drop_garbled = drop_garbled
        self.fragments = {}

    def parse(self, line, now=None):
        """Return a page dict or None."""
        now = int(time.time()) if now is None else now
        if POCSAG_RE.search(line):
            address, message, stamp = self._pocsag(line)
        elif FLEX_RE.search(line):
            address, message, stamp = self._flex(line)
        else:
            return None
        if not address or len(address) <= 2 or not message:
            return None
        return {'address': address.zfill(7), 'message': message,
                'datetime': stamp or now, 'source': self.identifier}

    def _pocsag(self, line):
        match = POCSAG_ADDRESS_RE.search(line)
        if not match:
            return None, None, None
        address = match.group(2).strip()
        if self.send_function_code:
            function = POCSAG_FUNCTION_RE.search(line)
            if function:
                address += function.group(3)
        stamp = None
        if 'Alpha:' in line:
            message = ALPHA_RE.search(line).group(1).strip()
            if self.drop_garbled:
                if is_garbled(message):
                    return address, None, None
                message = ANY_CONTROL.sub('', message)
            if self.use_timestamp:
                message, stamp = self._strip_stamp(message)
            return address, clean_text(message).strip(), stamp
        if 'Numeric:' in line:
            message = NUMERIC_RE.search(line).group(1).strip()
            return address, clean_text(message), stamp
        return address, None, None

    def _strip_stamp(self, message):
        """Legacy: take the first time stamp out of the page text."""
        if TEXT_STAMP_TEST.search(message):
            found = TEXT_STAMP.search(message)
            stamp = parse_text_stamp(found.group(0)) if found else None
            if stamp is not None:
                return TEXT_STAMP_TEST.sub('', message, count=1), stamp
        elif ISO_STAMP.search(message):
            stamp = parse_iso_stamp(ISO_STAMP.search(message).group(0))
            if stamp is not None:
                return ISO_STAMP.sub('', message, count=1), stamp
        return message, None

    def _flex(self, line):
        match = FLEX_ADDRESS_RE.search(line)
        if not match:
            return None, None, None
        address = match.group(1).strip()
        stamp = None
        if self.use_timestamp:
            if FLEX_TEXT_STAMP.search(line):
                stamp = parse_text_stamp(TEXT_STAMP.search(line).group(0))
            elif FLEX_ISO_STAMP.search(line):
                stamp = parse_iso_stamp(ISO_STAMP.search(line).group(0))
        if not FLEX_TYPE_RE.search(line):
            return address, None, None
        found = FLEX_MESSAGE_RE.search(line)
        if not found:
            return address, None, None
        message = found.group(1).strip()
        if FLEX_FRAGMENT.search(line):
            # Fragment: keep it for the completion line.
            self.fragments[address] = message
            return address, None, None
        if FLEX_COMPLETE.search(line):
            message = self.fragments.pop(address, '') + message
        return address, message, stamp


# -- spool and sender -----------------------------------------------------

class Spool(object):
    """One JSON file per page. Names sort in arrival order."""

    def __init__(self, directory):
        self.dir = os.path.abspath(directory)
        self.failed_dir = os.path.join(self.dir, 'failed')
        os.makedirs(self.failed_dir, mode=0o700, exist_ok=True)
        os.chmod(self.dir, 0o700)
        self._counter = itertools.count()
        self.changed = threading.Event()

    def put(self, page):
        name = '%020d-%06d.json' % (time.time_ns(),
                                    next(self._counter) % 1000000)
        tmp = os.path.join(self.dir, '.' + name + '.tmp')
        with open(tmp, 'w', encoding='utf-8') as handle:
            json.dump(page, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, os.path.join(self.dir, name))
        self.changed.set()
        return name

    def pending(self):
        return sorted(n for n in os.listdir(self.dir)
                      if n.endswith('.json') and not n.startswith('.'))

    def read(self, name):
        with open(os.path.join(self.dir, name), encoding='utf-8') as handle:
            return json.load(handle)

    def done(self, name):
        os.remove(os.path.join(self.dir, name))

    def fail(self, name):
        os.replace(os.path.join(self.dir, name),
                   os.path.join(self.failed_dir, name))


class PermanentError(Exception):
    """The server will never accept this page (bad key, bad data)."""


class Sender(object):

    def __init__(self, hostname, apikey, timeout=POST_TIMEOUT):
        base = str(hostname or '').rstrip('/')
        parts = urllib.parse.urlsplit(base)
        if parts.scheme not in ('http', 'https') or not parts.netloc:
            raise ValueError('hostname must be an http:// or https:// URL')
        self.url = base + '/api/messages'
        self.apikey = apikey
        self.timeout = timeout

    def send(self, page):
        """POST one page. Raise PermanentError or OSError on failure."""
        body = urllib.parse.urlencode(page).encode('utf-8')
        req = urllib.request.Request(self.url, data=body, method='POST',
                                     headers={'apikey': self.apikey,
                                              'User-Agent': USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.read(200).decode('utf-8', 'replace')
        except urllib.error.HTTPError as err:
            text = err.read(500).decode('utf-8', 'replace')
            # The server answers 500 for a missing field (legacy
            # contract); that page can never succeed.
            if (400 <= err.code < 500 and err.code not in (408, 429)) or \
                    'address or message missing' in text:
                raise PermanentError('HTTP %d: %s' % (err.code, text[:200]))
            raise OSError('HTTP %d' % err.code)


def run_sender(spool, sender, stop, idle=1.0):
    """Send spooled pages, oldest first, until `stop` is set."""
    backoff = 0
    while not stop.is_set():
        names = spool.pending()
        if not names:
            spool.changed.clear()
            spool.changed.wait(idle)
            continue
        name = names[0]
        try:
            page = spool.read(name)
            result = sender.send(page)
        except PermanentError as err:
            log.error('Page %s rejected, moved to failed/: %s', name, err)
            spool.fail(name)
            continue
        except ValueError as err:
            log.error('Page %s is not valid JSON, moved to failed/: %s',
                      name, err)
            spool.fail(name)
            continue
        except OSError as err:
            backoff = min(BACKOFF_MAX, max(1, backoff * 2))
            log.warning('Send failed (%s); %d page(s) waiting; retry in '
                        '%d s', err, len(names), backoff)
            stop.wait(backoff)
            continue
        backoff = 0
        spool.done(name)
        log.debug('Sent %s: %s', name, result)


def load_config(path):
    with open(path, encoding='utf-8') as handle:
        config = json.load(handle)
    if config.get('EAS'):
        log.info('EAS settings are ignored (EAS decoding was removed).')
    return config


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--config', default=DEFAULT_CONFIG)
    parser.add_argument('--spool-dir', default=DEFAULT_SPOOL,
                        help='Default: spool/ next to this script')
    parser.add_argument('--drain-seconds', type=float, default=30,
                        help='At end of input, wait this long for the '
                             'spool to empty (pages stay for next start)')
    parser.add_argument('--verbose', action='store_true')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else
                        logging.INFO, format='%(asctime)s %(message)s')

    config = load_config(args.config)
    sender = Sender(config.get('hostname'), config.get('apikey') or '')
    use_timestamp = config.get('useTimestamp')
    pages = Parser(identifier=str(config.get('identifier') or ''),
                   send_function_code=bool(config.get('sendFunctionCode')),
                   use_timestamp=True if use_timestamp is None
                   else bool(use_timestamp),
                   drop_garbled=bool(config.get('dropGarbled')))
    spool = Spool(args.spool_dir)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *a: stop.set())
    thread = threading.Thread(target=run_sender, args=(spool, sender, stop),
                              daemon=True)
    thread.start()
    waiting = len(spool.pending())
    if waiting:
        log.info('%d page(s) in the spool from an earlier run', waiting)

    try:
        for line in sys.stdin:
            if stop.is_set():
                break
            line = line.rstrip('\r\n')
            page = pages.parse(line)
            if page is None:
                log.debug('skip: %s', line)
                continue
            spool.put(page)
            log.info('%s: %s', page['address'], page['message'])
    except KeyboardInterrupt:
        pass
    log.info('Input ended')
    deadline = time.time() + args.drain_seconds
    while spool.pending() and time.time() < deadline and not stop.is_set():
        time.sleep(0.2)
    stop.set()
    thread.join(timeout=POST_TIMEOUT + 1)
    left = len(spool.pending())
    if left:
        log.warning('%d page(s) stay in %s for the next start', left,
                    spool.dir)
    return 0


if __name__ == '__main__':
    sys.exit(main())
