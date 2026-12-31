"""Alias source: get the alias list from another PagerMon server (D28).

Source side: feed() makes the list for GET /api/aliasFeed.
Subscriber side: run() gets the list and stores the differences.

Rules:
- The source controls alias, agency, icon and color of the aliases it
  made here. pluginconf and ignore always belong to this server.
- A local alias stays local when the source has the same address. An
  admin can give it to the source ("use source").
- An alias that the source no longer has is marked, not deleted.
- The feed has local aliases only. Thus lists do not travel through a
  chain of servers, and two servers can use each other as source.

The network request is made with no transaction open. The result is
stored in one transaction, and only if this run still has its token.
"""

import hashlib
import http.client
import json
import logging
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from django.db import transaction

from paging import queries, settings_store
from paging.models import AliasSource, AliasSyncEvent, Capcode

log = logging.getLogger(__name__)

FIELDS = ('alias', 'agency', 'icon', 'color')
FEED_FORMAT = 'pagermon-aliases'
FEED_VERSION = 1
FEED_PATH = '/api/aliasFeed'

MAX_BYTES = 5 * 1024 * 1024
MAX_ALIASES = 10000
MAX_TEXT = 1000
MAX_ADDRESS = 255
MAX_EVENTS = 5000
SOCKET_TIMEOUT = 10   # seconds, one network operation
FETCH_DEADLINE = 30   # seconds, the full download

DEFAULT_ICON = 'question'
DEFAULT_COLOUR = 'black'
# '#rgb', '#rrggbb' or a CSS colour name (legacy data has names: 'red').
COLOUR_RE = re.compile(r'(#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6}|[a-zA-Z]{3,20})\Z')
ICON_RE = re.compile(r'[a-z0-9-]{1,50}\Z')
_CONTROL_RE = re.compile(r'[\x00-\x1f\x7f]')
_ETAG_RE = re.compile(r'"[\x21\x23-\x7e]{1,150}"\Z')


class SyncError(Exception):
    """The list was not used. The text is safe to log and to show."""


# -- source side --------------------------------------------------------------

def feed():
    """Return (body bytes, etag) with every local alias of this server."""
    rows = {}
    # id order: for a doubled address, the alias that wins a match.
    for row in Capcode.objects.filter(from_source=False).order_by(
            'id').values('address', *FIELDS):
        rows.setdefault(row['address'], row)
    body = json.dumps(
        {'format': FEED_FORMAT, 'version': FEED_VERSION,
         'aliases': [rows[address] for address in sorted(rows)]},
        sort_keys=True, separators=(',', ':')).encode('utf-8')
    return body, '"%s"' % hashlib.sha256(body).hexdigest()


# -- subscriber: get and check the list ---------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the API key to another server."""

    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url, apikey, etag=''):
    """Return (body, etag), or (None, etag) if the list did not change."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.netloc:
        raise SyncError('The source URL must start with http:// or https://')
    headers = {'apikey': apikey, 'Accept': 'application/json',
               'User-Agent': 'PagerMon alias sync'}
    if etag:
        headers['If-None-Match'] = etag
    deadline = time.monotonic() + FETCH_DEADLINE
    try:
        request = urllib.request.Request(url.rstrip('/') + FEED_PATH,
                                         headers=headers)
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(request, timeout=SOCKET_TIMEOUT) as response:
            body = b''
            while True:
                chunk = response.read1(65536)
                if not chunk:
                    break
                body += chunk
                if len(body) > MAX_BYTES:
                    raise SyncError('The list is larger than %d MB'
                                    % (MAX_BYTES // 1024 // 1024))
                if time.monotonic() > deadline:
                    raise SyncError('The source is too slow')
            length = response.headers.get('Content-Length', '')
            if length.isdigit() and int(length) != len(body):
                raise SyncError('The download is not complete')
            new_etag = response.headers.get('ETag', '')
            return body, new_etag if _ETAG_RE.match(new_etag) else ''
    except urllib.error.HTTPError as err:
        err.close()
        if err.code == 304 and etag:
            return None, etag
        if err.code in (401, 403):
            raise SyncError('The source refused the API key (HTTP %d)'
                            % err.code)
        if err.code == 404:
            raise SyncError('The source has no alias feed (HTTP 404): it '
                            'must be a PagerMon version that has one')
        if 300 <= err.code < 400:
            raise SyncError('The source answered with a redirect (HTTP %d);'
                            ' use the final URL' % err.code)
        raise SyncError('The source answered HTTP %d' % err.code)
    except urllib.error.URLError as err:
        raise SyncError('No connection to the source: %s' % err.reason)
    except (OSError, http.client.HTTPException) as err:
        raise SyncError('The connection to the source failed: %s'
                        % type(err).__name__)
    except ValueError:
        # The text of this error can contain the API key.
        raise SyncError('The source URL or the API key is not valid')


def _clean_text(value, required=False):
    """Return clean text, None for no text, or raise ValueError."""
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise ValueError('not text')
    value = _CONTROL_RE.sub(' ', value).strip()
    value.encode('utf-8')  # A lone surrogate is a ValueError.
    if len(value) > MAX_TEXT:
        raise ValueError('text too long')
    if required and not value:
        raise ValueError('empty')
    return value or None


def _clean_row(row):
    """Return the shared fields of one row, or raise ValueError. A bad
    icon or colour gets the default: the name is what is important."""
    icon, colour = row.get('icon'), row.get('color')
    return {
        'alias': _clean_text(row.get('alias'), required=True),
        'agency': _clean_text(row.get('agency')),
        'icon': icon if isinstance(icon, str) and ICON_RE.match(icon)
        else DEFAULT_ICON,
        'color': colour if isinstance(colour, str) and
        COLOUR_RE.match(colour) else DEFAULT_COLOUR,
    }


def parse(body):
    """Return ({address: fields}, {addresses that were skipped}).

    A list that is not complete and correct as a whole is refused. One
    bad alias name does not stop the others.
    """
    try:
        data = json.loads(body.decode('utf-8'))
    except (ValueError, RecursionError):
        raise SyncError('The answer of the source is not correct JSON')
    if not isinstance(data, dict) or data.get('format') != FEED_FORMAT:
        raise SyncError('The answer of the source is not an alias list')
    if data.get('version') != FEED_VERSION:
        raise SyncError('The source uses a different list version')
    rows = data.get('aliases')
    if not isinstance(rows, list):
        raise SyncError('The answer of the source is not an alias list')
    if not rows:
        raise SyncError('The source sent an empty list; no alias changed')
    if len(rows) > MAX_ALIASES:
        raise SyncError('The source sent more than %d aliases' % MAX_ALIASES)
    good, skipped = {}, set()
    for row in rows:
        address = row.get('address') if isinstance(row, dict) else None
        if not isinstance(address, str) or not address.strip() or \
                len(address) > MAX_ADDRESS or _CONTROL_RE.search(address):
            raise SyncError('The list has an alias with a bad address')
        address = address.strip()
        if address in good or address in skipped:
            raise SyncError('The list has an address two times')
        try:
            address.encode('utf-8')
            good[address] = _clean_row(row)
        except ValueError:
            skipped.add(address)
    if not good:
        raise SyncError('The source sent no alias that is correct')
    return good, skipped


# -- subscriber: store the list -----------------------------------------------

def _values(capcode):
    return {name: getattr(capcode, name) for name in FIELDS}


def _difference(old, new):
    return '; '.join('%s: %s -> %s' % (name, old.get(name), new[name])
                     for name in FIELDS if old.get(name) != new[name])


def add_events(events, now=None):
    """Store [(address, action, detail)] and drop the oldest entries."""
    if not events:
        return
    now = int(time.time()) if now is None else now
    AliasSyncEvent.objects.bulk_create(
        [AliasSyncEvent(time=now, address=address, action=action,
                        detail=detail[:2000])
         for address, action, detail in events], batch_size=500)
    keep = AliasSyncEvent.objects.order_by('-id').values_list(
        'id', flat=True)[MAX_EVENTS:MAX_EVENTS + 1].first()
    if keep is not None:
        AliasSyncEvent.objects.filter(id__lte=keep).delete()


def _create(missing):
    """Make the aliases that this server does not have.

    A new alias can win over a local wildcard alias. It gets the plugin
    settings and the filter of that alias, so a sync does not change
    which pages are stored and notified.
    """
    wildcards = {c.id: c for c in Capcode.objects.all()
                 if '_' in c.address or '%' in c.address}
    ids = json.dumps(sorted(wildcards))
    new = []
    for address, fields in missing:
        winner = None
        if wildcards:
            winner = wildcards.get(queries.match_among(address, ids))
        new.append(Capcode(
            address=address, from_source=True, source_data=fields,
            pluginconf=dict(winner.pluginconf or {}) if winner else {},
            ignore=winner.ignore if winner else False, **fields))
    Capcode.objects.bulk_create(new, batch_size=500)


def store(aliases, skipped, token, etag, now=None):
    """Make this server agree with the list. Return a count per action,
    or None if a newer run or a settings change took over."""
    now = int(time.time()) if now is None else now
    events = []
    with transaction.atomic():
        source = AliasSource.objects.filter(pk=AliasSource.PK, token=token,
                                            enabled=True)
        if not token or not source.exists():
            return None
        known = set()
        for capcode in list(Capcode.objects.order_by('id')):
            address = capcode.address
            known.add(address)
            if address in skipped:
                continue
            theirs = aliases.get(address)
            before = capcode.source_data
            update = {}
            if before != theirs:
                update['source_data'] = theirs
            if capcode.from_source:
                if theirs is None:
                    if before is not None:
                        events.append((address, 'removed', capcode.alias))
                else:
                    if before is None:
                        events.append((address, 'restored', capcode.alias))
                    mine = _values(capcode)
                    if mine != theirs:
                        update.update({name: theirs[name] for name in FIELDS
                                       if mine[name] != theirs[name]})
                        events.append((address, 'changed',
                                       _difference(mine, theirs)))
            elif theirs is not None and before is None:
                events.append((address, 'kept local',
                               _difference(_values(capcode), theirs) or
                               'same as the source'))
            if update:
                Capcode.objects.filter(pk=capcode.pk).update(**update)
        missing = [(address, aliases[address])
                   for address in sorted(aliases) if address not in known]
        if missing:
            _create(missing)
            events.extend((address, 'added', fields['alias'])
                          for address, fields in missing)
        add_events(events, now)
        source.update(etag=etag, last_check=now,
                      last_success=now, last_error='')
    counts = {}
    for _address, action, _detail in events:
        counts[action] = counts.get(action, 0) + 1
    if skipped:
        counts['skipped'] = len(skipped)
        log.warning('Alias source: %d aliases skipped (bad text), first: %r',
                    len(skipped), sorted(skipped)[0])
    return counts


# -- subscriber: one check ----------------------------------------------------

def is_due(source, now):
    """The second test is for a clock that went back (a Raspberry Pi has
    no battery clock)."""
    return source.enabled and (
        source.next_check <= now or
        source.next_check > now + source.interval * 60)


def _claim(force):
    """Take the next check for this process. Return the source or None."""
    now = int(time.time())
    source = AliasSource.objects.filter(pk=AliasSource.PK).first()
    if source is None or not source.enabled or \
            not (force or is_due(source, now)):
        return None   # No write lock for the usual answer.
    with transaction.atomic():
        source = AliasSource.objects.filter(pk=AliasSource.PK).first()
        if source is None or not source.enabled or \
                not (force or is_due(source, now)):
            return None
        source.token = secrets.token_hex(16)
        source.next_check = now + source.interval * 60
        source.save(update_fields=['token', 'next_check'])
    return source


def run(force=False):
    """Do one check if it is due. Return None (nothing to do) or a dict of
    counts ({} = no change). Raise SyncError if the list was not used."""
    source = _claim(force)
    if source is None:
        return None
    mine = AliasSource.objects.filter(pk=AliasSource.PK, token=source.token)
    try:
        body, etag = fetch(source.url, source.apikey, source.etag)
        if body is None:
            now = int(time.time())
            mine.update(last_check=now, last_success=now, last_error='')
            return {}
        aliases, skipped = parse(body)
        counts = store(aliases, skipped, source.token, etag)
    except SyncError as err:
        mine.update(last_check=int(time.time()), last_error=str(err))
        if str(err) != source.last_error:   # Log a long failure one time.
            log.warning('Alias source: %s', err)
        raise
    if counts is None:
        return None
    if counts:
        log.info('Alias source: %s', summary(counts))
    if counts.get('added'):
        try:
            log.info('Alias source: %d messages linked again',
                     queries.relink_messages())
        except Exception:
            # The aliases are stored. Offer the manual refresh.
            log.exception('Alias source: relink failed')
            settings_store.set_value('aliases.refreshRequired', True)
    return counts


def summary(counts):
    return ', '.join('%d %s' % (counts[action], action)
                     for action in sorted(counts)) or 'no change'


# -- subscriber: admin actions ------------------------------------------------

def get_source():
    return AliasSource.objects.filter(pk=AliasSource.PK).first()


def aliases_changed():
    """Call after each alias change by an admin. The next check then gets
    the full list, also if the list at the source did not change."""
    settings_store.set_value('aliases.refreshRequired', True)
    AliasSource.objects.filter(pk=AliasSource.PK).exclude(etag='').update(
        etag='')


def use_source(ids):
    """Give local aliases to the source. Return the number changed."""
    events = []
    with transaction.atomic():
        for capcode in Capcode.objects.filter(
                pk__in=ids, from_source=False, source_data__isnull=False):
            theirs = {name: capcode.source_data.get(name) for name in FIELDS}
            events.append((capcode.address, 'use source',
                           _difference(_values(capcode), theirs) or
                           'same as the source'))
            Capcode.objects.filter(pk=capcode.pk).update(
                from_source=True, **theirs)
        add_events(events)
    return len(events)


def make_local(ids):
    """Take aliases back from the source. Return the number changed."""
    with transaction.atomic():
        rows = Capcode.objects.filter(pk__in=ids, from_source=True)
        events = [(c.address, 'made local', c.alias) for c in rows]
        rows.update(from_source=False)
        add_events(events)
    return len(events)


def remove_source():
    """Stop the subscription. All aliases stay, as local aliases."""
    with transaction.atomic():
        AliasSource.objects.all().delete()
        Capcode.objects.filter(from_source=True).update(from_source=False)
        Capcode.objects.filter(source_data__isnull=False).update(
            source_data=None)
