"""Run plugins for the ingest pipeline (docs/ARCHITECTURE.md §5, D7).

Before plugins run in the request, in a fixed order. After plugins and
on_store work run on a bounded thread pool after the transaction
commits. A failing plugin is logged; it never stops the other plugins
or the ingest.

Known limit (D7): work in the pool queue, or in a delay, is lost if the
process stops.
"""

import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from django.db import connection

from paging import queries, settings_store
from plugins.after import (SMTP, AdvancedWebhook, Discord, Gotify, Pushover,
                           Shell, SimpleWebhook, Slack, Telegram)
from plugins.base import BeforeContext, PluginError
from plugins.before import Filter, MessageRepeat, RegexReplace

log = logging.getLogger('plugins')

BEFORE = [Filter(), RegexReplace(), MessageRepeat()]
AFTER = [SimpleWebhook(), AdvancedWebhook(), Gotify(), Pushover(),
         Telegram(), Discord(), Slack(), SMTP(), Shell()]
REGISTRY = {p.name: p for p in BEFORE + AFTER}
REMOVED = ('MicrosoftTeams', 'Twitter', 'Prowl', 'Template')

# Copies of after plugins (docs/PLUGINS.md). The default instance has the
# plain plugin name as its key (legacy shape). A copy has the key
# '<Name>#<n>', n >= 2. Numbers come from the setting plugins.nextCopy
# and are not used again after a delete, so old alias settings of a
# deleted copy can never enable a new copy.
AFTER_NAMES = tuple(p.name for p in AFTER)
COPY_SEP = '#'
COPY_LABEL = '_label'
MAX_COPIES = 20
LABEL_MAX = 50
_COPY_RE = re.compile(r'^([A-Za-z]+)#([2-9]|[1-9][0-9]{1,2})$')

WORKERS = 4
MAX_PENDING = 200

_executor = None
_executor_lock = threading.Lock()
_pending = threading.BoundedSemaphore(MAX_PENDING)


def set_executor(executor):
    """Replace the pool (tests use a synchronous one)."""
    global _executor
    _executor = executor


def get_executor():
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=WORKERS,
                                           thread_name_prefix='plugin')
        return _executor


def copy_key(name, number):
    return '%s%s%d' % (name, COPY_SEP, number)


def split_key(key):
    """Return (plugin name, copy number) for an after-plugin copy key,
    (key, None) for a plain key, or None for a key that is not valid."""
    if not isinstance(key, str):
        return None
    if COPY_SEP not in key:
        return key, None
    match = _COPY_RE.match(key)
    if match is None or match.group(1) not in AFTER_NAMES:
        return None
    return match.group(1), int(match.group(2))


def is_known_key(key):
    parts = split_key(key)
    return parts is not None and parts[0] in REGISTRY


def copy_title(key, conf=None):
    """Display name: 'Telegram', 'Telegram #2' or 'Telegram #2 - VIC'."""
    parts = split_key(key)
    if parts is None or parts[1] is None:
        return str(key)
    title = '%s #%d' % parts
    label = (conf or {}).get(COPY_LABEL) if isinstance(conf, dict) else None
    return '%s - %s' % (title, label) if label else title


def after_instances(confs):
    """(plugin, key, conf) for every configured after plugin instance, in
    plugin order; the default instance first, then copies by number."""
    copies = {}
    for key, conf in confs.items():
        parts = split_key(key)
        if parts and parts[1] is not None and isinstance(conf, dict):
            copies.setdefault(parts[0], []).append((parts[1], key, conf))
    for plugin in AFTER:
        conf = confs.get(plugin.name)
        if isinstance(conf, dict):
            yield plugin, plugin.name, conf
        for _number, key, conf in sorted(copies.get(plugin.name, ())):
            yield plugin, key, conf


def _enabled(plugins):
    confs = settings_store.get('plugins')
    for plugin in plugins:
        conf = confs.get(plugin.name)
        if isinstance(conf, dict) and conf.get('enable'):
            yield plugin, conf


def _enabled_after():
    for plugin, key, conf in after_instances(settings_store.get('plugins')):
        if conf.get('enable'):
            yield plugin, key, conf


def run_before(data):
    """Return (data, ignore, alias_id, on_store)."""
    ctx = BeforeContext(data)
    for plugin, conf in _enabled(BEFORE):
        try:
            plugin.run(ctx, conf)
        except Exception:
            log.exception('Plugin %s failed (before)', plugin.name)
        if ctx.ignore:
            break
    return ctx.data, ctx.ignore, ctx.alias_id, ctx.on_store


def message_snapshot(message_id):
    """The legacy 'row' given to after plugins, read once after commit."""
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT %s, c.pluginconf FROM messages m LEFT JOIN capcodes c '
            'ON c.id = m.alias_id WHERE m.id = %%s' % queries.SELECT_COLUMNS,
            [message_id])
        row = cursor.fetchone()
    if row is None:
        return None
    snapshot = dict(zip(queries.FULL_KEYS, row[:-1]))
    if snapshot['ignore'] is not None:
        snapshot['ignore'] = int(snapshot['ignore'])
    try:
        snapshot['pluginconf'] = json.loads(row[-1]) if row[-1] else {}
    except ValueError:
        snapshot['pluginconf'] = {}
    return snapshot


def after_commit(message_id, on_store=()):
    """Called by transaction.on_commit. Queue the after work."""
    row = message_snapshot(message_id)
    if row is None:
        return
    jobs = [(key, _bind(plugin, key, conf), 0)
            for plugin, key, conf in _enabled_after()]
    jobs.extend(on_store)
    for name, job, delay in jobs:
        if not _pending.acquire(blocking=False):
            log.error('Plugin queue full (%d); %s for message %s dropped',
                      MAX_PENDING, name, message_id)
            continue
        if delay > 0:
            # The timer waits, not a pool worker, so other plugins are not
            # held up. The job keeps its queue slot, so the number of
            # timers has a limit (MAX_PENDING).
            timer = threading.Timer(delay, _submit, (name, job, dict(row)))
            timer.daemon = True
            timer.start()
        else:
            _submit(name, job, dict(row))


def _submit(name, job, row):
    """Give a job to the pool. The caller holds a _pending slot."""
    try:
        get_executor().submit(_run_job, name, job, row)
    except RuntimeError:
        _pending.release()
        log.exception('Plugin pool is shut down; %s dropped', name)


def _bind(plugin, key, conf):
    return lambda row: plugin.run(row, conf, key=key)


def _run_job(name, job, row):
    try:
        job(row)
    except PluginError as err:
        log.error('Plugin %s failed for message %s: %s', name,
                  row.get('id'), err)
    except Exception:
        log.exception('Plugin %s crashed for message %s', name,
                      row.get('id'))
    finally:
        _pending.release()
