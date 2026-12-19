"""After plugins: notifications. Each runs on the worker pool.

Escaping: message text comes from radio, so every plugin escapes it for
the target format (JSON, HTML, Telegram Markdown, Slack mrkdwn). Legacy
did not; a quote or '*' in a page broke the notification.
"""

import datetime
import email.utils
import html
import json
import os
import re
import signal
import smtplib
import ssl
import subprocess
from email.message import EmailMessage

from django.conf import settings as django_settings

from plugins import http
from plugins.base import (Plugin, PluginError, alias_conf, alias_enabled,
                          log, select_value, text_value, title)

FILTER_OPTIONS = [{'value': '0', 'text': 'Per alias only'},
                  {'value': '1', 'text': 'Defined aliases'},
                  {'value': '2', 'text': 'All messages'}]
SHELL_TIMEOUT = 10
SMTP_TIMEOUT = 10
WEBHOOK_FIELDS = ('address', 'message', 'source', 'timestamp', 'alias_id',
                  'alias', 'agency', 'icon', 'color')


def _webhook_selected(row, name, config):
    """Legacy filterMode: 0 per alias, 1 any known alias, 2 all."""
    mode = str(select_value(config.get('filterMode'), '0'))
    return (alias_enabled(row, name) or mode == '2'
            or (mode == '1' and row.get('alias_id')))


class SimpleWebhook(Plugin):
    name = 'SimpleWebhook'
    scope = 'after'
    description = 'Generic HTTP post webhook'
    config = [
        {'name': 'URL', 'label': 'Webhook URL', 'type': 'text',
         'required': True, 'description': 'Destination webhook URL'},
        {'name': 'filterMode', 'label': 'Filter mode', 'type': 'select',
         'required': True, 'options': FILTER_OPTIONS,
         'description': 'Filter mode to use (all messages, all defined '
                        'aliases, per alias only)'},
    ] + [
        {'name': 'send' + label, 'label': 'Send ' + field, 'type': 'checkbox',
         'description': "Include '%s' field in the JSON payload" % field}
        for field, label in (('address', 'Address'), ('message', 'Message'),
                             ('source', 'Source'),
                             ('timestamp', 'Timestamp'),
                             ('alias_id', 'AliasId'), ('alias', 'Alias'),
                             ('agency', 'Agency'), ('icon', 'Icon'),
                             ('color', 'Color'))
    ]
    alias_config = [
        {'name': 'enable', 'label': 'Enable', 'type': 'checkbox',
         'description': 'Enable sending messages that match this alias via '
                        'Simple Webhook'},
    ]
    _flags = {'address': 'sendAddress', 'message': 'sendMessage',
              'source': 'sendSource', 'timestamp': 'sendTimestamp',
              'alias_id': 'sendAliasId', 'alias': 'sendAlias',
              'agency': 'sendAgency', 'icon': 'sendIcon',
              'color': 'sendColor'}

    def run(self, row, config, key=None):
        if not _webhook_selected(row, key or self.name, config):
            return
        payload = {field: row.get(field) for field in WEBHOOK_FIELDS
                   if config.get(self._flags[field])}
        http.post_json(config.get('URL'), payload, headers={
            'User-Agent': 'Pagermon - Simple Webhook Plugin'})
        log.info('SimpleWebhook: Message Sent')


class AdvancedWebhook(Plugin):
    name = 'AdvancedWebhook'
    scope = 'after'
    description = 'Advanced HTTP post webhook'
    config = [
        {'name': 'URL', 'label': 'Webhook URL', 'type': 'text',
         'required': True, 'description': 'Destination webhook URL'},
        {'name': 'contentType', 'label': 'Content type', 'type': 'text',
         'required': True,
         'description': 'Content type header to use (eg - application/json)'},
        {'name': 'filterMode', 'label': 'Filter mode', 'type': 'select',
         'required': True, 'options': FILTER_OPTIONS,
         'description': 'Filter mode to use (all messages, all defined '
                        'aliases, per alias only)'},
        {'name': 'contentTemplate', 'label': 'Content template',
         'type': 'text', 'required': True,
         'description': 'Template of content to send. /<field>/ will be '
                        'replaced with the contents for the message'},
    ]
    alias_config = [
        {'name': 'enable', 'label': 'Enable', 'type': 'checkbox',
         'description': 'Enable sending messages that match this alias via '
                        'Advanced Webhook'},
    ]

    _MARKER = re.compile('/(%s)/' % '|'.join(WEBHOOK_FIELDS))

    @classmethod
    def render(cls, template, row, content_type):
        """Replace /field/ markers in one pass, so text inside a value
        (from radio) is never read as a marker. In a JSON content type
        the values are JSON-escaped (legacy put raw text into JSON)."""
        is_json = 'json' in content_type.lower()

        def value(match):
            text = text_value(row.get(match.group(1)))
            return json.dumps(text)[1:-1] if is_json else text
        return cls._MARKER.sub(value, template or '')

    def run(self, row, config, key=None):
        if not _webhook_selected(row, key or self.name, config):
            return
        content_type = config.get('contentType') or \
            'application/json;charset=utf-8'
        body = self.render(config.get('contentTemplate'), row, content_type)
        http.post(config.get('URL'), body.encode('utf-8'), content_type,
                  headers={'User-Agent': 'Pagermon - Advanced Webhook '
                                         'Plugin'})
        log.info('AdvancedWebhook: Message Sent')


class Gotify(Plugin):
    name = 'Gotify'
    scope = 'after'
    description = 'Push notifications with Gotify'
    config = [
        {'name': 'URL', 'label': 'Gotify URL', 'type': 'text',
         'required': True,
         'description': 'Gotify domain URL eq. https://example.org (Note: '
                        'without /message)'},
        {'name': 'APIKey', 'label': 'APP API key', 'type': 'text',
         'required': True, 'description': 'APP API key'},
    ]
    alias_config = [
        {'name': 'enable', 'label': 'Enable', 'type': 'checkbox',
         'description': 'Enable sending messages that match this alias via '
                        'Gotify'},
        {'name': 'priority', 'label': 'Priority', 'type': 'number',
         'description': 'Priority of the message'},
    ]

    @staticmethod
    def url(config):
        url = str(config.get('URL') or '').rstrip('/')
        if not re.match(r'^https?://', url):
            url = 'https://' + url
        port = str(config.get('port') or '').strip()
        if port.isdigit():
            url = '%s:%d' % (url, int(port))
        return url + '/message'

    def run(self, row, config, key=None):
        conf = alias_conf(row, key or self.name)
        if not conf.get('enable'):
            return
        try:
            priority = int(conf.get('priority') or 1)
        except (TypeError, ValueError):
            priority = 1
        http.post_json(self.url(config), {
            'title': title(row), 'message': row['message'],
            'priority': priority,
        }, headers={'X-Gotify-Key': str(config.get('APIKey') or '')})
        log.info('Gotify: Message Sent')


class Pushover(Plugin):
    name = 'Pushover'
    scope = 'after'
    description = 'Push notifications on mobile devices.'
    api_url = 'https://api.pushover.net/1/messages.json'
    config = [
        {'name': 'pushAPIKEY', 'label': 'API key', 'type': 'text',
         'description': 'Application key supplied by Pushover.'},
    ]
    alias_config = [
        {'name': 'enable', 'label': 'Enable', 'type': 'checkbox',
         'description': 'Enable sending messages that match this alias via '
                        'Pushover'},
        {'name': 'priority', 'label': 'Priority', 'type': 'select',
         'description': 'Priority of the message',
         'options': [{'value': '-2', 'text': 'Lowest Priority'},
                     {'value': '-1', 'text': 'Low Priority'},
                     {'value': '0', 'text': 'Normal Priority'},
                     {'value': '1', 'text': 'High Priority'},
                     {'value': '2', 'text': 'Emergency Priority'}]},
        {'name': 'group', 'label': 'User/Group key', 'type': 'text',
         'description': 'Pushover destination for messages'},
        {'name': 'sound', 'label': 'Sound', 'type': 'select',
         'description': 'Sets the notification sound. Leave blank for the '
                        'default sound.',
         'options': [{'value': v, 'text': v or '(default)'} for v in (
             '', 'pushover', 'bike', 'bugle', 'cashregister', 'classical',
             'cosmic', 'falling', 'gamelan', 'incoming', 'intermission',
             'magic', 'mechanical', 'pianobar', 'siren', 'spacealarm',
             'tugboat', 'alien', 'climb', 'persistent', 'echo', 'updown',
             'none')]},
    ]

    def run(self, row, config, key=None):
        conf = alias_conf(row, key or self.name)
        if not conf.get('enable'):
            return
        group = str(conf.get('group') or '')
        if group in ('', '0'):
            raise PluginError('Pushover: %s has no User/Group key'
                              % row['address'])
        priority = str(select_value(conf.get('priority'), '0'))
        fields = {'token': str(config.get('pushAPIKEY') or ''),
                  'user': group, 'message': row['message'][:1024],
                  'title': title(row)[:250], 'priority': priority}
        sound = select_value(conf.get('sound'))
        if sound:
            fields['sound'] = sound
        if priority == '2':
            fields.update({'retry': 60, 'expire': 240})
            log.info('Pushover: sending EMERGENCY notification')
        http.post_form(self.api_url, fields)
        log.info('Pushover: Message Sent')


def _telegram_escape(text):
    """Telegram legacy Markdown: escape _ * ` [ outside entities."""
    return re.sub(r'([_*`\[])', r'\\\1', text_value(text))


class Telegram(Plugin):
    name = 'Telegram'
    scope = 'after'
    description = 'Push messages to Telegram channel'
    api_base = 'https://api.telegram.org'
    config = [
        {'name': 'teleAPIKEY', 'label': 'Bot API key', 'type': 'text',
         'description': 'API key for Telegram'},
    ]
    alias_config = [
        {'name': 'enable', 'label': 'Enable', 'type': 'checkbox',
         'description': 'Send matching messages to your Telegram channel'},
        {'name': 'chat', 'label': 'Chat ID', 'type': 'text',
         'description': 'Telegram chat ID to send to'},
    ]

    def run(self, row, config, key=None):
        conf = alias_conf(row, key or self.name)
        if not conf.get('enable'):
            return
        chat = str(conf.get('chat') or '')
        if chat in ('', '0'):
            raise PluginError('Telegram: %s has no chat ID'
                              % row['address'])
        token = str(config.get('teleAPIKEY') or '')
        if not re.match(r'^[A-Za-z0-9:_-]+$', token):
            raise PluginError('Telegram: the bot API key is not valid')
        text = '*%s*\nMessage: %s' % (_telegram_escape(title(row)),
                                      _telegram_escape(row['message']))
        http.post_json('%s/bot%s/sendMessage' % (self.api_base, token), {
            'chat_id': chat, 'text': text[:4096], 'parse_mode': 'Markdown'})
        log.info('Telegram: Message Sent')


# Colour names for Discord embeds (legacy used the colornames package).
# Basic CSS names; other names give no colour.
CSS_COLOURS = {
    'black': 0x000000, 'silver': 0xC0C0C0, 'gray': 0x808080,
    'grey': 0x808080, 'white': 0xFFFFFF, 'maroon': 0x800000,
    'red': 0xFF0000, 'purple': 0x800080, 'fuchsia': 0xFF00FF,
    'green': 0x008000, 'lime': 0x00FF00, 'olive': 0x808000,
    'yellow': 0xFFFF00, 'navy': 0x000080, 'blue': 0x0000FF,
    'teal': 0x008080, 'aqua': 0x00FFFF, 'orange': 0xFFA500,
    'pink': 0xFFC0CB, 'brown': 0xA52A2A, 'gold': 0xFFD700,
    'darkred': 0x8B0000, 'darkgreen': 0x006400, 'darkblue': 0x00008B,
}


def colour_int(value):
    text = str(value or '').strip().lower()
    if re.match(r'^#[0-9a-f]{6}$', text):
        return int(text[1:], 16)
    return CSS_COLOURS.get(text)


class Discord(Plugin):
    name = 'Discord'
    scope = 'after'
    description = 'Send messages to a Discord webhook'
    alias_config = [
        {'name': 'enable', 'label': 'Enable', 'type': 'checkbox',
         'description': 'Send messages matching this alias to Discord '
                        'webhook'},
        {'name': 'webhook', 'label': 'Webhook URL', 'type': 'text',
         'description': 'Full URL of Discord webhook'},
    ]

    def run(self, row, config, key=None):
        conf = alias_conf(row, key or self.name)
        if not conf.get('enable'):
            return
        url = str(conf.get('webhook') or '')
        if url in ('', '0'):
            raise PluginError('Discord: %s has no webhook URL'
                              % row['address'])
        embed = {
            'title': ('**%s**' % title(row))[:256],
            'description': row['message'][:4096],
            'timestamp': datetime.datetime.now(
                datetime.timezone.utc).isoformat(),
            'author': {'name': 'PagerMon'},
        }
        hostname = os.environ.get('HOSTNAME', '')
        if re.match(r'^https?://', hostname):
            embed['author']['url'] = hostname
        colour = colour_int(row.get('color'))
        if colour is not None:
            embed['color'] = colour
        http.post_json(url, {'embeds': [embed]})
        log.info('Discord: Message Sent')


def _slack_escape(text):
    """Slack mrkdwn control characters."""
    return text_value(text).replace('&', '&amp;').replace(
        '<', '&lt;').replace('>', '&gt;')


class Slack(Plugin):
    name = 'Slack'
    scope = 'after'
    description = 'Push messages to Slack Channel'
    api_url = 'https://slack.com/api/chat.postMessage'
    config = [
        {'name': 'bottoken', 'label': 'Bot token', 'type': 'text',
         'description': 'Bot Token for your Slack App'},
    ]
    alias_config = [
        {'name': 'enable', 'label': 'Enable', 'type': 'checkbox',
         'description': 'Send matching messages to your Slack Channel'},
        {'name': 'channel', 'label': 'Channel', 'type': 'text',
         'description': 'Name or ID of the Slack channel to post to'},
    ]

    def run(self, row, config, key=None):
        conf = alias_conf(row, key or self.name)
        if not conf.get('enable'):
            return
        token = str(config.get('bottoken') or '')
        channel = str(conf.get('channel') or '')
        if token in ('', '0') or channel in ('', '0'):
            raise PluginError('Slack: %s has no bot token or channel'
                              % row['address'])
        text = '*%s*\nMessage: %s' % (_slack_escape(title(row)),
                                      _slack_escape(row['message']))
        _status, body = http.post_json(
            self.api_url, {'channel': channel, 'text': text},
            headers={'Authorization': 'Bearer ' + token})
        # Slack answers HTTP 200 with ok=false on errors.
        try:
            result = json.loads(body)
        except ValueError:
            result = {}
        if not result.get('ok'):
            raise PluginError('Slack: %s' % result.get('error', body[:200]))
        log.info('Slack: Message Sent')


def _header(text):
    """No CR/LF in mail headers (header injection)."""
    return re.sub(r'[\r\n]+', ' ', text_value(text))


class SMTP(Plugin):
    name = 'SMTP'
    scope = 'after'
    description = 'Send messages via email'
    config = [
        {'name': 'mailFrom', 'label': 'From address', 'type': 'text',
         'description': 'Mail will be sent from this address'},
        {'name': 'mailFromName', 'label': 'From name', 'type': 'text',
         'description': 'From name in email headers'},
        {'name': 'server', 'label': 'Server', 'type': 'text',
         'description': 'SMTP server hostname'},
        {'name': 'port', 'label': 'Port', 'type': 'text',
         'description': 'SMTP server port'},
        {'name': 'username', 'label': 'Username', 'type': 'text',
         'description': 'For authentication with the mail server'},
        {'name': 'password', 'label': 'Password', 'type': 'password',
         'description': 'For authentication with the mail server'},
        {'name': 'secure', 'label': 'Secure (TLS on connect)',
         'type': 'checkbox',
         'description': 'Use TLS from the start (port 465). If not set, '
                        'STARTTLS is used when the server offers it.'},
        {'name': 'allowInvalidCert', 'label': 'Allow invalid certificate',
         'type': 'checkbox',
         'description': 'Do not check the server TLS certificate. Legacy '
                        'never checked it. Use only for a trusted relay '
                        'with a self-signed certificate.'},
    ]
    alias_config = [
        {'name': 'enable', 'label': 'Enable', 'type': 'checkbox',
         'description': 'Enable sending messages that match this alias via '
                        'SMTP'},
        {'name': 'mailto', 'label': 'Recipients', 'type': 'text',
         'description': 'Recipients for this capcode, comma separated'},
    ]

    @staticmethod
    def build(row, config, recipients):
        msg = EmailMessage()
        msg['From'] = email.utils.formataddr(
            (_header(config.get('mailFromName') or ''),
             _header(config.get('mailFrom') or '')))
        msg['To'] = ', '.join(recipients)
        msg['Subject'] = _header(title(row))
        msg['Date'] = email.utils.formatdate(localtime=False)
        msg.set_content(row['message'])
        msg.add_alternative('<b>%s</b>' % html.escape(row['message']),
                            subtype='html')
        return msg

    def run(self, row, config, key=None):
        conf = alias_conf(row, key or self.name)
        if not conf.get('enable'):
            return
        recipients = [_header(r).strip() for r in
                      str(conf.get('mailto') or '').split(',') if r.strip()]
        if not recipients:
            raise PluginError('SMTP: %s has no recipients' % row['address'])
        msg = self.build(row, config, recipients)
        context = ssl.create_default_context()
        if config.get('allowInvalidCert'):
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        secure = bool(config.get('secure'))
        host = str(config.get('server') or '')
        try:
            port = int(str(config.get('port') or '').strip()
                       or (465 if secure else 25))
        except ValueError:
            raise PluginError('SMTP: port is not a number')
        try:
            if secure:
                client = smtplib.SMTP_SSL(host, port, context=context,
                                          timeout=SMTP_TIMEOUT)
            else:
                client = smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT)
            with client:
                client.ehlo()
                if not secure and client.has_extn('starttls'):
                    client.starttls(context=context)
                    client.ehlo()
                if config.get('username'):
                    client.login(str(config['username']),
                                 str(config.get('password') or ''))
                client.send_message(msg)
        except (smtplib.SMTPException, OSError) as err:
            raise PluginError('SMTP: %s' % err)
        log.info('SMTP: Message sent to %d recipients', len(recipients))


# Only these variables reach a script; the server environment can hold
# secrets (PAGERMON_SECRET_KEY).
SHELL_ENV_KEYS = ('PATH', 'LANG', 'LC_ALL', 'TZ', 'HOME')


class Shell(Plugin):
    """Run DATA_DIR/scripts/<alias id>.sh with sh (Linux only).

    Arguments as legacy: $1 address, $2 message, $3 JSON of the message.
    The same JSON is also on stdin. There is no shell between the server
    and the script, so message text cannot become a command.
    """
    name = 'Shell'
    scope = 'after'
    description = ('Run a shell script for selected aliases. The script '
                   'is <alias id>.sh in the data directory under scripts/.')
    alias_config = [
        {'name': 'enable', 'label': 'Enable', 'type': 'checkbox',
         'description': 'Enable running of shell script for this alias.'},
        {'name': 'overrideAlias', 'label': 'Use the script of alias ID',
         'type': 'number',
         'description': 'Use the script of another alias - enter its ID'},
    ]

    @staticmethod
    def script_dir():
        return os.path.join(str(django_settings.DATA_DIR), 'scripts')

    def run(self, row, config, key=None):
        conf = alias_conf(row, key or self.name)
        if not conf.get('enable'):
            return
        script_id = row.get('alias_id')
        try:
            override = int(conf.get('overrideAlias') or 0)
        except (TypeError, ValueError):
            override = 0
        if override > 0:
            script_id = override
        if script_id is None:
            return
        path = os.path.join(self.script_dir(), '%d.sh' % int(script_id))
        if not os.path.isfile(path):
            log.info('Shell: %s does not exist', path)
            return
        data = json.dumps(row)
        env = {k: os.environ[k] for k in SHELL_ENV_KEYS if k in os.environ}
        try:
            # A new session, so a timeout can stop the script and every
            # process it started (subprocess.run stops only `sh`).
            proc = subprocess.Popen(
                ['sh', path, row['address'], row['message'], data],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, cwd=self.script_dir(), env=env,
                start_new_session=True)
        except OSError as err:
            raise PluginError('Shell: %s' % err)
        try:
            _out, err_text = proc.communicate(data.encode('utf-8'),
                                              timeout=SHELL_TIMEOUT)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise PluginError('Shell: %s ran longer than %d s and was '
                              'stopped' % (path, SHELL_TIMEOUT))
        if err_text:
            log.error('Shell: %s stderr: %s', path,
                      err_text[:1000].decode('utf-8', 'replace'))
        log.info('Shell: %s finished with code %d', path, proc.returncode)
