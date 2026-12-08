"""Run plugins for the ingest pipeline (docs/ARCHITECTURE.md §5, D7).

Before plugins run in the request, in a fixed order. After plugins and
on_store work run on a bounded thread pool after the transaction
commits. A failing plugin is logged; it never stops the other plugins
or the ingest.

Known limit (D7): work in the pool queue is lost if the process stops.
"""

import json
import logging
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


def _enabled(plugins):
    confs = settings_store.get('plugins')
    for plugin in plugins:
        conf = confs.get(plugin.name)
        if isinstance(conf, dict) and conf.get('enable'):
            yield plugin, conf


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
    jobs = [(plugin.name, _bind(plugin.run, conf))
            for plugin, conf in _enabled(AFTER)]
    jobs.extend(on_store)
    for name, job in jobs:
        if not _pending.acquire(blocking=False):
            log.error('Plugin queue full (%d); %s for message %s dropped',
                      MAX_PENDING, name, message_id)
            continue
        try:
            get_executor().submit(_run_job, name, job, dict(row))
        except RuntimeError:
            _pending.release()
            log.exception('Plugin pool is shut down; %s dropped', name)


def _bind(run, conf):
    return lambda row: run(row, conf)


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
