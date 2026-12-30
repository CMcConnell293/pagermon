"""Before plugins: Filter, RegexReplace, MessageRepeat.

They run in this fixed order (docs/ARCHITECTURE.md §5): Filter first,
so ignored pages are not changed or forwarded; RegexReplace next, so
the changed text is what is stored and forwarded.
"""

import math
import re

from plugins import http
from plugins.base import Plugin, PluginError, log
from plugins.jsregex import compile_js, replace_first


def _search(pattern, text, rule):
    try:
        return compile_js(pattern).search(text) is not None
    except re.error as err:
        raise PluginError('Filter %s: bad regex %r: %s'
                          % (rule, pattern, err))


class Filter(Plugin):
    name = 'Filter'
    scope = 'before'
    description = 'Filter incoming messages based on regex'
    config = [
        {'name': 'ignoreAddress', 'label': 'Ignore Address', 'type': 'text',
         'description': 'If message address matches regex pattern, stop '
                        'processing and ignore'},
        {'name': 'ignoreMessage', 'label': 'Ignore Message', 'type': 'text',
         'description': 'If message content matches regex pattern, stop '
                        'processing and ignore'},
        {'name': 'ignoreallbutAddress', 'label': 'Ignore all except Address',
         'type': 'text',
         'description': 'If message address does not match regex pattern, '
                        'stop processing and ignore'},
        {'name': 'ignoreallbutMessage', 'label': 'Ignore all except Message',
         'type': 'text',
         'description': 'If message content does not match regex pattern, '
                        'stop processing and ignore'},
    ]

    def run(self, ctx, config):
        data = ctx.data
        rules = [
            ('ignoreallbutAddress', 'address', False),
            ('ignoreallbutMessage', 'message', False),
            ('ignoreAddress', 'address', True),
            ('ignoreMessage', 'message', True),
        ]
        for key, field, ignore_on_match in rules:
            pattern = config.get(key)
            if not pattern:
                continue
            if _search(pattern, data[field], key) == ignore_on_match:
                log.info('Filter: %s ignores the message', key)
                ctx.ignore = True


class RegexReplace(Plugin):
    name = 'RegexReplace'
    scope = 'before'
    description = ('Option to allow matching and replacing against '
                   'incoming messages')
    config = [
        {'name': 'regexReplaceMatchRegex', 'label': 'Regex to match with',
         'type': 'text',
         'description': 'If the message content matches this regex '
                        'pattern, its matching part will be replaced with '
                        'the below text.'},
        {'name': 'regexReplaceString',
         'label': 'Replacement text for matched Regex', 'type': 'text',
         'description': 'This string will be what replaces the matched '
                        'regex sections.'},
    ]

    def run(self, ctx, config):
        pattern = config.get('regexReplaceMatchRegex')
        if not pattern:
            return
        try:
            ctx.data['message'] = replace_first(
                pattern, config.get('regexReplaceString') or '',
                ctx.data['message'])
        except re.error as err:
            raise PluginError('RegexReplace: bad regex %r: %s'
                              % (pattern, err))


MAX_REPEAT_DELAY = 30.0


def _repeat_delay(value):
    """Seconds to wait before a repeat: 0 to MAX_REPEAT_DELAY. A bad value
    is logged and gives 0, so a config error never stops a page."""
    text = str(value or '').strip()
    if not text:
        return 0.0
    try:
        delay = float(text)
    except ValueError:
        delay = math.nan
    if not math.isfinite(delay) or delay < 0:
        log.error('MessageRepeat: bad delay %r; no delay used', value)
        return 0.0
    if delay > MAX_REPEAT_DELAY:
        log.warning('MessageRepeat: delay %r is too long; %d s used',
                    value, MAX_REPEAT_DELAY)
        return MAX_REPEAT_DELAY
    return delay


class MessageRepeat(Plugin):
    """Forward stored messages to another PagerMon server.

    Legacy posted from inside the request, before the duplicate check.
    Now the forward runs after commit, so duplicates and filtered pages
    are not forwarded. Loop rule as legacy: a message that arrives with
    our own UUID is ignored.

    With repeatSource, only pages from our own receiver are forwarded:
    the source must match, and the page must have no UUID. A page with a
    UUID came from another server's MessageRepeat. That server keeps the
    source, so without the UUID check our own page could return and be
    forwarded again.

    With repeatDelay, the forward waits. A legacy server can store two
    copies of a page that arrive within a few milliseconds. The delay
    lets that server store the copy from its own receiver first, so its
    duplicate check finds the page and drops our copy.
    """
    name = 'MessageRepeat'
    scope = 'before'
    description = 'A Plugin to forward message to another PagerMon Server'
    config = [
        {'name': 'repeatURI', 'label': 'API URL to forward messages to',
         'type': 'text', 'required': True,
         'description': 'This is the URL we should repeat new messages to. '
                        'EG: http://yourdomain.com:3000/api/messages'},
        {'name': 'repeatAPIKEY', 'label': 'API Key for the URL above',
         'type': 'text', 'required': True,
         'description': 'This is the API key used to authenticate to with '
                        'the above URL'},
        {'name': 'repeatUUID', 'label': 'UUID for outgoing messages',
         'type': 'text', 'required': True,
         'description': 'This is used to stop messages entering a loop - '
                        'You can enter any random text here'},
        {'name': 'repeatSource', 'label': 'Only repeat this source',
         'type': 'text',
         'description': 'Forward only pages that your own receiver sends '
                        'with this source name (exact text). Pages that '
                        'another server repeated to you are not forwarded. '
                        'Leave empty to forward all pages'},
        {'name': 'repeatDelay', 'label': 'Delay (seconds)',
         'type': 'text',
         'description': 'Wait this long before the page is forwarded '
                        '(0 to 30). Use 2 if the other server has its own '
                        'receiver and stores your copy as a duplicate. '
                        'Leave empty for no delay'},
    ]

    def run(self, ctx, config):
        uri = config.get('repeatURI')
        if not uri:
            return
        uuid = str(config.get('repeatUUID') or '')
        if not uuid:
            log.error('MessageRepeat: UUID is not set - Please enter a UUID')
        elif ctx.data.get('UUID') == uuid:
            log.info('MessageRepeat: Loop detected - Message not forwarded')
            ctx.ignore = True
            return
        source = str(config.get('repeatSource') or '').strip()
        if source and (ctx.data['source'].strip() != source or
                       ctx.data.get('UUID')):
            log.debug('MessageRepeat: Not from source %r - Message not '
                      'forwarded', source)
            return
        key = config.get('repeatAPIKEY') or ''

        def forward(row):
            http.post_json(uri, {
                'address': row['address'], 'message': row['message'],
                'source': row['source'], 'datetime': row['timestamp'],
                'UUID': uuid,
            }, headers={'apikey': key,
                        'User-Agent': 'Pagermon - Message Repeat Plugin'})
            log.info('MessageRepeat: Message Sent')

        ctx.on_store.append((self.name, forward,
                             _repeat_delay(config.get('repeatDelay'))))
