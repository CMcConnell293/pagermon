"""Message ingest (contract C1).

Steps:
1. Validate the input.
2. Before plugins (outside the transaction: they may call the network).
3. One IMMEDIATE transaction: duplicate check, capcode match, insert.
   IMMEDIATE takes the SQLite write lock at BEGIN, so two requests with
   the same page cannot both pass the duplicate check (legacy kept an
   in-memory buffer per process for this, and raced across processes).
4. After plugins and on_store work (MessageRepeat), queued on commit.
"""

import logging
import re
import time

from django.db import transaction

from paging import queries, settings_store
from paging.models import Capcode, Message
from plugins import runner
from plugins.jsregex import replace_first

log = logging.getLogger(__name__)

ADDRESS_MAX = 255
RESULT_DUPLICATE = 'Ignoring duplicate'
RESULT_FILTERED = 'Ignoring filtered'


class IngestError(ValueError):
    pass


def _text(value):
    if value is None or isinstance(value, (dict, list)):
        return ''
    if isinstance(value, bool):
        return ''
    return str(value)


def parse_datetime(value, now):
    """Unix seconds as int. Missing or invalid -> receive time (owner
    decision 2026-12-08; legacy stored 1, which is 1970)."""
    if value is None or isinstance(value, bool) or value == '':
        return now
    try:
        stamp = int(float(str(value).strip()))
    except (ValueError, OverflowError):
        log.warning('Ingest: invalid datetime %r; using receive time',
                    value)
        return now
    if stamp < 0:
        log.warning('Ingest: negative datetime %r; using receive time',
                    value)
        return now
    return stamp


def validate(payload, now=None):
    """Return a clean dict or raise IngestError (legacy: HTTP 500)."""
    if not isinstance(payload, dict):
        raise IngestError('Error - address or message missing')
    now = int(time.time()) if now is None else now
    address = _text(payload.get('address')).strip()
    message = _text(payload.get('message'))
    if not address or not message:
        raise IngestError('Error - address or message missing')
    if len(address) > ADDRESS_MAX:
        raise IngestError('Error - address too long')
    return {
        'address': address,
        'message': message,
        'source': _text(payload.get('source')) or 'UNK',
        'datetime': parse_datetime(payload.get('datetime'), now),
        'UUID': _text(payload.get('UUID')),
    }


def _is_duplicate(data, settings):
    """Legacy DB duplicate rules (legacy/server/routes/api.js).

    With a duplicate key regex (D25), the texts are compared after the
    regex replace; the stored text is not changed. A bad regex, or no
    limit and no time window, falls back to the exact compare (a page is
    never dropped because of a config error).

    Scope 'all' (D26) compares with recent pages on all capcodes, so one
    page sent to many capcodes is stored once (the first copy wins). It
    needs a limit or a time window; without one, the same capcode is used.
    """
    limit = settings['messages.duplicateLimit']
    window = settings['messages.duplicateTime']
    scope_all = settings['messages.duplicateScope'] == 'all'
    if scope_all and not (limit or window):
        log.warning('Duplicate scope "all" not used: duplicate limit and '
                    'time are both 0; same capcode used')
        scope_all = False
    candidates = Message.objects.all()
    if not scope_all:
        candidates = candidates.filter(address=data['address'])
    if limit or window:
        recent = Message.objects.all()
        if window:
            recent = recent.filter(timestamp__gt=data['datetime'] - window)
        recent = recent.order_by('-id').values('id')
        if limit:
            recent = recent[:limit]
        candidates = candidates.filter(id__in=recent)
    pattern = settings['messages.duplicateKeyRegex']
    if pattern:
        if not (limit or window):
            log.warning('Duplicate key regex not used: duplicate limit and '
                        'time are both 0; exact compare used')
        else:
            replacement = settings['messages.duplicateKeyReplace']
            try:
                key = replace_first(pattern, replacement, data['message'])
                return any(
                    replace_first(pattern, replacement, text) == key
                    for text in candidates.values_list('message', flat=True))
            except re.error as err:
                log.error('Duplicate key regex %r is bad (%s); exact compare '
                          'used', pattern, err)
    return candidates.filter(message=data['message']).exists()


def ingest(payload):
    """Store one message. Return the new id (int) or a result string."""
    data = validate(payload)
    data, ignore, alias_override, on_store = runner.run_before(data)
    if ignore:
        return RESULT_FILTERED
    settings = settings_store.get_all()
    with transaction.atomic():
        if settings['messages.duplicateFiltering'] and \
                _is_duplicate(data, settings):
            log.info('Ignoring duplicate: %r', data['message'][:80])
            return RESULT_DUPLICATE
        alias_id, ignored = queries.match_capcode(data['address'])
        if ignored:
            log.info('Ignoring filtered address %s', data['address'])
            return RESULT_FILTERED
        if alias_override:
            if Capcode.objects.filter(pk=alias_override).exists():
                alias_id = alias_override
            else:
                log.error('Ingest: plugin alias id %r does not exist',
                          alias_override)
        message = Message.objects.create(
            address=data['address'], message=data['message'],
            source=data['source'], timestamp=data['datetime'],
            alias_id=alias_id)
        transaction.on_commit(
            lambda: runner.after_commit(message.id, on_store))
    return message.id
