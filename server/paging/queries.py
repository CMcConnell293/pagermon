"""SQL for alias matching, message lists and search (contracts C2, C3).

One place builds the join and the visibility filter for every read, so
the list, search and count queries cannot disagree. All user input goes
in as bound parameters.
"""

import math
import re

from django.db import connection, transaction

from paging import settings_store

# Contract C3: the capcode address is a LIKE pattern. The most specific
# pattern wins: '_' -> '%' makes wildcards sort below digits, so DESC
# puts exact addresses first. Same expression as legacy.
SPECIFICITY = "REPLACE(address, '_', '%%')"
MATCH_CAPCODE_SQL = (
    'SELECT id, ignore FROM capcodes WHERE %%s LIKE address '
    'ORDER BY %s DESC, id ASC LIMIT 1' % SPECIFICITY)
MATCH_AMONG_SQL = (
    'SELECT id FROM capcodes '
    'WHERE id IN (SELECT value FROM json_each(%%s)) AND %%s LIKE address '
    'ORDER BY %s DESC, id ASC LIMIT 1' % SPECIFICITY)
REFRESH_ALIASES_SQL = (
    'UPDATE messages SET alias_id = (%(sub)s) '
    'WHERE alias_id IS NOT (%(sub)s)' % {
        'sub': ('SELECT c.id FROM capcodes c '
                'WHERE messages.address LIKE c.address '
                "ORDER BY REPLACE(c.address, '_', '%%') DESC, c.id ASC "
                'LIMIT 1')})

SELECT_COLUMNS = (
    'm.id, m.address, m.message, m.source, m.timestamp, m.alias_id, '
    'c.alias, c.agency, c.icon, c.color, c.ignore, '
    'CASE WHEN NOT c.address = m.address THEN 1 ELSE 0 END AS wildcard')
FULL_KEYS = ('id', 'address', 'message', 'source', 'timestamp', 'alias_id',
             'alias', 'agency', 'icon', 'color', 'ignore', 'wildcard')
HIDDEN_KEYS = ('id', 'message', 'source', 'timestamp', 'alias_id', 'alias',
               'agency', 'icon', 'color', 'ignore')

_LEADING_INT = re.compile(r'^\s*([+-]?\d+)')
_FTS_TOKEN = re.compile(r'\S+')
_CONTROL_CHARS = re.compile(r'[\x00-\x1f\x7f]')


def match_capcode(address):
    """Return (capcode_id, ignore) for an address, or (None, False)."""
    with connection.cursor() as cursor:
        cursor.execute(MATCH_CAPCODE_SQL, [address])
        row = cursor.fetchone()
    if row is None:
        return None, False
    return row[0], bool(row[1])


def match_among(address, capcode_ids_json):
    """As match_capcode, but only among a JSON list of capcode ids.
    Returns a capcode id or None."""
    with connection.cursor() as cursor:
        cursor.execute(MATCH_AMONG_SQL, [capcode_ids_json, address])
        row = cursor.fetchone()
    return row[0] if row else None


def refresh_aliases():
    """Link every message to its best capcode. Return the rows changed."""
    with connection.cursor() as cursor:
        # An empty params list makes Django turn '%%' into '%'.
        cursor.execute(REFRESH_ALIASES_SQL, [])
        return cursor.rowcount


def relink_messages():
    """As refresh_aliases, but in many short transactions.

    refresh_aliases holds the write lock until every message is checked,
    so on a large database ingest can time out. This is for work without
    an admin present: one match per address, and a lock only to change
    the rows of one address.
    """
    with connection.cursor() as cursor:
        cursor.execute('SELECT DISTINCT address, alias_id FROM messages')
        pairs = cursor.fetchall()
    changed = 0
    best = {}
    for address, alias_id in pairs:
        if address not in best:
            best[address] = match_capcode(address)[0]
        if best[address] == alias_id:
            continue
        with transaction.atomic(), connection.cursor() as cursor:
            # Match again: an admin can change aliases between the reads.
            now_best = match_capcode(address)[0]
            cursor.execute('UPDATE messages SET alias_id = %s WHERE '
                           'address = %s AND alias_id IS NOT %s',
                           [now_best, address, now_best])
            changed += cursor.rowcount
    return changed


# -- request parameters ----------------------------------------------------

def parse_page(value):
    """Legacy: parseInt(page); page 1 -> index 0; bad or < 1 -> 0."""
    if value is None:
        return 0
    found = _LEADING_INT.match(value)
    page = int(found.group(1)) if found else 0
    return page - 1 if page > 0 else 0


def parse_limit(value, settings):
    """1..maxLimit, else defaultLimit (legacy allowed 0 and negatives)."""
    try:
        limit = int(str(value).strip())
    except (TypeError, ValueError):
        limit = 0
    if 1 <= limit <= settings['messages.maxLimit']:
        return limit
    return settings['messages.defaultLimit']


def fts_query(text):
    """Make a safe FTS5 query: every word is a quoted phrase (implicit AND).

    A trailing '*' keeps prefix search, as FTS3 allowed. FTS syntax in
    user input (quotes, AND/OR/NEAR, column filters) cannot break the
    query or raise an SQL error.
    """
    terms = []
    # A NUL inside a quoted FTS5 string ends it early (SQL error); other
    # control characters are not useful in a search. Treat them as spaces.
    text = _CONTROL_CHARS.sub(' ', text)
    for token in _FTS_TOKEN.findall(text):
        prefix = token.endswith('*')
        word = token.rstrip('*')
        if not word:
            continue
        terms.append('"%s"%s' % (word.replace('"', '""'),
                                 '*' if prefix else ''))
    return ' '.join(terms)


# -- reads -----------------------------------------------------------------

def _visibility(viewer, settings):
    """Return (join_sql, where_list) for the viewer and the PDW mode."""
    pdw = settings['messages.pdwMode']
    admin_show = settings['messages.adminShow'] and viewer.is_pdw_admin
    if pdw and not admin_show:
        # PDW mode: only messages to known, not-ignored capcodes.
        return ('JOIN capcodes c ON c.id = m.alias_id', ['c.ignore = 0'])
    return ('LEFT JOIN capcodes c ON c.id = m.alias_id',
            ['(c.ignore = 0 OR c.ignore IS NULL)'])


def project(row, viewer, settings):
    """Turn a SELECT_COLUMNS row into the legacy JSON object."""
    full = dict(zip(FULL_KEYS, row))
    if full['ignore'] is not None:
        full['ignore'] = int(full['ignore'])
    if settings['messages.HideCapcode'] and not viewer.sees_hidden_fields:
        return {key: full[key] for key in HIDDEN_KEYS}
    return full


def _page_response(viewer, settings, from_sql, where, params, page, limit):
    """Run count + page queries. Return the legacy {init, messages} dict."""
    where_sql = ' AND '.join(where) if where else '1'
    with connection.cursor() as cursor:
        cursor.execute('SELECT count(*) FROM %s WHERE %s'
                       % (from_sql, where_sql), params)
        count = cursor.fetchone()[0]
        if count == 0:
            return {'init': {}, 'messages': []}
        page_count = int(math.ceil(count / float(limit)))
        if page > page_count:
            page = 0
        offset = limit * page
        cursor.execute(
            'SELECT %s FROM %s WHERE %s '
            'ORDER BY m.timestamp DESC, m.id DESC LIMIT %%s OFFSET %%s'
            % (SELECT_COLUMNS, from_sql, where_sql),
            params + [limit, offset])
        rows = cursor.fetchall()
    if not rows:
        return {'init': {}, 'messages': []}
    init = {
        'limit': limit,
        'replaceText': settings['messages.replaceText'],
        'currentPage': page,
        'pageCount': page_count,
        'msgCount': count,
        'offset': offset,
        'offsetEnd': offset + limit,
    }
    return {'init': init,
            'messages': [project(r, viewer, settings) for r in rows]}


def list_messages(viewer, page, limit, since_id=None):
    settings = settings_store.get_all()
    join, where = _visibility(viewer, settings)
    params = []
    if since_id is not None:
        where = where + ['m.id > %s']
        params.append(since_id)
    return _page_response(viewer, settings, 'messages m ' + join, where,
                          params, page, limit)


def search_messages(viewer, page, limit, q='', agency='', address='',
                    alias='', since_id=None):
    """Legacy semantics: if q is set, the other filters are not used."""
    settings = settings_store.get_all()
    join, where = _visibility(viewer, settings)
    params = []
    if since_id is not None:
        where = where + ['m.id > %s']
        params.append(since_id)
    from_sql = 'messages m ' + join
    query = fts_query(q) if q else ''
    if q and not query:
        return {'init': {}, 'messages': []}
    if query:
        from_sql = ('messages_search s JOIN messages m ON m.id = s.rowid '
                    + join)
        where = where + ['messages_search MATCH %s']
        params.append(query)
    else:
        if address:
            where = where + ['(m.address LIKE %s OR m.source = %s)']
            params.extend([address, address])
        if agency:
            where = where + ['m.alias_id IN (SELECT id FROM capcodes '
                             'WHERE agency = %s AND ignore = 0)']
            params.append(agency)
        if alias:
            where = where + ['m.alias_id = %s']
            params.append(alias)
    return _page_response(viewer, settings, from_sql, where, params, page,
                          limit)


def get_message(viewer, message_id):
    """Contract C2 /messages/:id with the D12 and bug fixes.

    Missing -> []. Ignored capcode -> {}. PDW mode and no alias -> {}.
    Else [row] (an array in all modes, D12).
    """
    settings = settings_store.get_all()
    try:
        message_id = int(message_id)
    except (TypeError, ValueError):
        return []
    with connection.cursor() as cursor:
        cursor.execute('SELECT %s FROM messages m LEFT JOIN capcodes c '
                       'ON c.id = m.alias_id WHERE m.id = %%s'
                       % SELECT_COLUMNS, [message_id])
        row = cursor.fetchone()
    if row is None:
        return []
    item = project(row, viewer, settings)
    if item['ignore'] == 1:
        return {}
    if settings['messages.pdwMode'] and not item['alias']:
        return {}
    return [item]
