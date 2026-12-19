"""Import a legacy PagerMon (Node, v0.3.x) SQLite database and config.

Contract C5: a legacy messages.db imports with no data loss. The legacy
files are opened read-only and are never changed.

The import runs in one transaction. If any step fails, nothing is
written. The target database must be empty.
"""

import datetime
import json
import logging
import sqlite3
import urllib.parse

from django.db import transaction

from accounts.models import ApiKey, User, hash_key
from paging import settings_store
from paging.models import Capcode, Message
from plugins.runner import REMOVED as REMOVED_PLUGINS
from plugins.runner import is_known_key as known_plugin

log = logging.getLogger(__name__)

BATCH_SIZE = 2000
# Legacy refused to start below this user_version (pre v0.2.3 schema).
MIN_LEGACY_USER_VERSION = 20181118
# Example keys from legacy config/default.json. Never import them.
DEFAULT_KEYS = ('reallylongkeythatneedstobechanged', 'whydoyouneedtwokeys')
REQUIRED_TABLES = ('messages', 'capcodes')


class LegacyImportError(Exception):
    pass


class Report(object):
    """Counts and warnings from one import."""

    def __init__(self):
        self.counts = {}
        self.warnings = []

    def count(self, name, amount=1):
        self.counts[name] = self.counts.get(name, 0) + amount

    def warn(self, text):
        self.warnings.append(text)
        log.warning(text)


def open_legacy_db(path):
    """Open the legacy database read-only."""
    uri = 'file:%s?mode=ro' % urllib.parse.quote(str(path))
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.execute('SELECT 1 FROM sqlite_master')
    except sqlite3.Error as err:
        raise LegacyImportError('Cannot open %s read-only: %s' % (path, err))
    conn.row_factory = sqlite3.Row
    return conn


def check_legacy_db(conn):
    tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    missing = [t for t in REQUIRED_TABLES if t not in tables]
    if missing:
        raise LegacyImportError('Not a PagerMon database; missing tables: %s'
                                % ', '.join(missing))
    version = conn.execute('PRAGMA user_version').fetchone()[0]
    if 0 < version < MIN_LEGACY_USER_VERSION:
        raise LegacyImportError(
            'Legacy schema version %s is too old. Upgrade the legacy '
            'install to v0.3.x first.' % version)
    return 'users' in tables


def check_target_empty():
    if (Message.objects.exists() or Capcode.objects.exists()
            or User.objects.exists() or ApiKey.objects.exists()):
        raise LegacyImportError(
            'The target database is not empty. Import into a new database.')


# -- value conversion ------------------------------------------------------

def to_bool_flag(value):
    """Legacy stores 0/1 as int or as text."""
    return str(value).strip().lower() in ('1', 'true')


def to_int_or_none(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def to_text(value):
    return '' if value is None else str(value)


def parse_pluginconf(value, report, capcode_id):
    if value in (None, '', 'null'):
        return {}
    try:
        conf = json.loads(value)
    except (TypeError, ValueError):
        report.warn('capcode %s: pluginconf is not valid JSON; set to {}'
                    % capcode_id)
        report.count('capcodes.bad_pluginconf')
        return {}
    if not isinstance(conf, dict):
        report.count('capcodes.bad_pluginconf')
        return {}
    for name in REMOVED_PLUGINS:
        if conf.pop(name, None) is not None:
            report.count('capcodes.removed_plugin_conf')
    for name in conf:
        if not known_plugin(name):
            # Kept, as other unknown keys; it does not run (see import_config).
            report.count('capcodes.unknown_plugin_conf')
    return conf


def parse_lastlogon(value):
    """Legacy wrote two formats: 'YYYY-MM-DD HH:mm:ss' and epoch ms.

    The text format was in the legacy server's local time zone, which
    the import cannot know. It is read as UTC.
    """
    if value in (None, ''):
        return None
    number = to_int_or_none(value)
    if number is not None:
        seconds = number / 1000.0 if number > 10 ** 11 else number
        return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc)
    try:
        parsed = datetime.datetime.strptime(str(value), '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None
    return parsed.replace(tzinfo=datetime.timezone.utc)


# -- table imports ---------------------------------------------------------

def import_capcodes(conn, report):
    rows = []
    for row in conn.execute('SELECT * FROM capcodes ORDER BY id'):
        rows.append(Capcode(
            id=row['id'],
            address=to_text(row['address']),
            alias=to_text(row['alias']),
            agency=row['agency'],
            icon=row['icon'],
            color=row['color'],
            pluginconf=parse_pluginconf(row['pluginconf'], report,
                                        row['id']),
            ignore=to_bool_flag(row['ignore']),
        ))
    Capcode.objects.bulk_create(rows, batch_size=BATCH_SIZE)
    report.count('capcodes', len(rows))
    return {c.id for c in rows}


def import_messages(conn, report, capcode_ids):
    cursor = conn.execute('SELECT * FROM messages ORDER BY id')
    while True:
        chunk = cursor.fetchmany(BATCH_SIZE)
        if not chunk:
            break
        objs = []
        for row in chunk:
            alias_id = row['alias_id']
            if alias_id is not None and alias_id not in capcode_ids:
                report.count('messages.orphan_alias_cleared')
                alias_id = None
            timestamp = to_int_or_none(row['timestamp'])
            if timestamp is None and row['timestamp'] is not None:
                report.count('messages.bad_timestamp_cleared')
            objs.append(Message(
                id=row['id'],
                address=to_text(row['address']),
                message=to_text(row['message']),
                source=to_text(row['source']),
                timestamp=timestamp,
                alias_id=alias_id,
            ))
        Message.objects.bulk_create(objs, batch_size=BATCH_SIZE)
        report.count('messages', len(objs))


def import_users(conn, report):
    rows = []
    for row in conn.execute('SELECT * FROM users ORDER BY id'):
        password = to_text(row['password'])
        if password.startswith('$2'):
            password = 'bcrypt$' + password
        else:
            report.warn('user %s: password is not a bcrypt hash; the user '
                        'must reset it' % row['username'])
            password = '!'  # Unusable password.
        role = row['role'] if row['role'] in ('admin', 'user') else 'user'
        rows.append(User(
            id=row['id'],
            username=to_text(row['username']),
            password=password,
            first_name=to_text(row['givenname']),
            last_name=to_text(row['surname']),
            email=to_text(row['email']),
            role=role,
            is_active=row['status'] == 'active',
            last_login=parse_lastlogon(row['lastlogondate']),
        ))
    User.objects.bulk_create(rows, batch_size=BATCH_SIZE)
    report.count('users', len(rows))


# -- config ----------------------------------------------------------------

def _lookup(config, dotted):
    node = config
    for part in dotted.split('.'):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(dotted)
        node = node[part]
    return node


def _coerce(value, default):
    """Legacy settings UI sometimes stored numbers and booleans as text."""
    expected = type(default)
    if type(value) is expected:
        return value
    if expected is int and isinstance(value, str) and value.strip().isdigit():
        return int(value)
    if expected is bool and isinstance(value, str):
        if value.strip().lower() in ('true', 'false'):
            return value.strip().lower() == 'true'
    raise TypeError


def import_config(config, report):
    for dotted, default in settings_store.DEFAULTS.items():
        try:
            value = _lookup(config, dotted)
        except KeyError:
            continue
        if dotted == 'plugins' and isinstance(value, dict):
            for name in REMOVED_PLUGINS:
                if value.pop(name, None) is not None:
                    report.warn('plugin %s is not in this version; its '
                                'settings were not imported' % name)
            for name in sorted(value):
                if not known_plugin(name):
                    # e.g. a hand-made copy of a legacy plugin file
                    # (Telegram2.js). Imported, but nothing runs it.
                    report.warn('plugin %s is not known to this version; '
                                'its settings were imported but it will not '
                                'run. To run it, add a copy of the plugin in '
                                'Settings and enter its settings again'
                                % name)
        try:
            settings_store.set_value(dotted, _coerce(value, default))
            report.count('settings')
        except TypeError:
            report.warn('setting %s has an unexpected value %r; the default '
                        'is used' % (dotted, value))

    if str((config.get('database') or {}).get('aliasRefreshRequired')) \
            == '1':
        settings_store.set_value('aliases.refreshRequired', True)

    keys = (config.get('auth') or {}).get('keys') or []
    seen = set()
    for entry in keys:
        raw = (entry or {}).get('key') or ''
        name = (entry or {}).get('name') or 'imported'
        if not raw.strip():
            continue
        if raw in DEFAULT_KEYS:
            report.warn('API key "%s" is a legacy example key; not imported'
                        % name)
            continue
        if hash_key(raw) in seen:
            continue
        seen.add(hash_key(raw))
        ApiKey.objects.add_existing_key(name[:100], ApiKey.SCOPE_ADMIN, raw)
        report.count('api_keys')
    if seen:
        report.warn('Imported API keys have admin scope (as legacy). Give '
                    'decoders new ingest-only keys when you can.')


def run_import(db_path, config_path=None):
    """Import everything. Return a Report. Raise LegacyImportError."""
    report = Report()
    config = None
    if config_path:
        try:
            with open(config_path, 'r', encoding='utf-8') as handle:
                config = json.load(handle)
        except (OSError, ValueError) as err:
            raise LegacyImportError('Cannot read %s: %s' % (config_path, err))
        if not isinstance(config, dict):
            raise LegacyImportError('%s is not a JSON object' % config_path)
    conn = open_legacy_db(db_path)
    try:
        has_users = check_legacy_db(conn)
        with transaction.atomic():
            check_target_empty()
            capcode_ids = import_capcodes(conn, report)
            # The FTS5 insert trigger reads capcodes, so capcodes first.
            import_messages(conn, report, capcode_ids)
            if has_users:
                import_users(conn, report)
            else:
                report.warn('No users table in the legacy database; no '
                            'users were imported')
            if config is not None:
                import_config(config, report)
    finally:
        conn.close()
    return report
