"""Server-agnostic contract scenarios.

Each group starts from a fresh server with the seed data in
legacy/server/knex/seeds/test_data.js:

  messages (id: address, source, timestamp)
    1: 1234567  Client 1  1529487722
    2: 1234567  Client 2  1529488007
    3: 1234568  Client 1  1529489509
    4: 1234569  Client 3  1529495672
    5: 1234570  Client 4  1529494321
  capcodes (id: address, alias, agency, ignore)
    1: 1234567  Fire Brigade    FIRE       0
    2: 1234568  Ambulance 1     AMBULANCE  0
    3: 1234569  Police Station  POLICE     0
    4: 1234570  Ignore Capcode  IGNORE     1

Roles: 'anon' (no auth), 'apikey' (valid key header), 'badkey' (invalid
key header), 'admin' and 'user' (session login).

Step ids are stable names. The 'contract' tag refers to the contract
table in docs/ARCHITECTURE.md.
"""

# Fixed times so the records are deterministic.
T0 = 1700000000
HOSTILE_HTML = '<img src=x onerror=alert(1)><script>alert(2)</script>'


def _post(step_id, payload, role='apikey', as_json=False):
    step = {'id': step_id, 'contract': 'C1', 'as': role,
            'method': 'POST', 'path': '/api/messages'}
    step['json' if as_json else 'form'] = payload
    return step


def _refresh(step_id):
    """Link existing messages to capcodes (the seed data has no links)."""
    return {'id': step_id, 'contract': 'C3', 'as': 'apikey',
            'method': 'POST', 'path': '/api/capcodeRefresh', 'json': {}}


def _get(step_id, path, role='anon', contract='C2'):
    return {'id': step_id, 'contract': contract, 'as': role,
            'method': 'GET', 'path': path}


INGEST = {
    'name': 'ingest',
    'steps': [
        _post('ingest.form.ok', {'address': '1234567',
                                 'message': 'Form encoded message',
                                 'datetime': T0, 'source': 'CT'}),
        _post('ingest.json.ok', {'address': '1234568',
                                 'message': 'JSON message',
                                 'datetime': T0 + 1, 'source': 'CT'},
              as_json=True),
        _post('ingest.json.repeat_uuid', {'address': '1234569',
                                          'message': 'Repeated message',
                                          'datetime': T0 + 2,
                                          'source': 'CT',
                                          'UUID': 'other-server-uuid'},
              as_json=True),
        _post('ingest.no_datetime_no_source', {'address': '1234567',
                                               'message': 'No time'}),
        _post('ingest.badkey', {'address': '1234567', 'message': 'x',
                                'datetime': T0, 'source': 'CT'},
              role='badkey'),
        _post('ingest.nokey', {'address': '1234567', 'message': 'x',
                               'datetime': T0, 'source': 'CT'},
              role='anon'),
        _post('ingest.user_session', {'address': '1234567', 'message': 'x',
                                      'datetime': T0, 'source': 'CT'},
              role='user'),
        _post('ingest.missing_message', {'address': '1234567',
                                         'datetime': T0}),
        _post('ingest.missing_address', {'message': 'no address',
                                         'datetime': T0}),
        _post('ingest.duplicate', {'address': '1234567',
                                   'message': 'Form encoded message',
                                   'datetime': T0 + 5, 'source': 'CT'}),
        _post('ingest.ignored_capcode', {'address': '1234570',
                                         'message': 'To ignored capcode',
                                         'datetime': T0 + 6,
                                         'source': 'CT'}),
        _post('ingest.unknown_capcode', {'address': '7654321',
                                         'message': 'No alias',
                                         'datetime': T0 + 7,
                                         'source': 'CT'}),
        _get('ingest.read.form', '/api/messages/6'),
        _get('ingest.read.json', '/api/messages/7'),
        _get('ingest.read.unknown_capcode', '/api/messages/10'),
        # Hostile input: RF data is attacker-controlled.
        _post('ingest.hostile.html', {'address': '1234567',
                                      'message': HOSTILE_HTML,
                                      'datetime': T0 + 8, 'source': 'CT'}),
        _get('ingest.hostile.html.read', '/api/messages/11'),
        _post('ingest.hostile.sql_dquote', {'address': '12"34567',
                                            'message': 'dquote address',
                                            'datetime': T0 + 9,
                                            'source': 'CT'}),
        _post('ingest.hostile.sql_squote', {'address': "12'34567",
                                            'message': 'squote address',
                                            'datetime': T0 + 10,
                                            'source': 'CT'}),
        _post('ingest.hostile.sql_like', {'address': '%',
                                          'message': 'like wildcard address',
                                          'datetime': T0 + 11,
                                          'source': 'CT'}),
        _get('ingest.after_hostile.list', '/api/messages?limit=20'),
    ],
}

WILDCARD = {
    'name': 'wildcard',
    'steps': [
        {'id': 'wildcard.capcode.create', 'contract': 'C3', 'as': 'apikey',
         'method': 'POST', 'path': '/api/capcodes',
         'json': {'address': '12345__', 'alias': 'Wildcard 12345__',
                  'agency': 'WILD', 'icon': 'question', 'color': 'black',
                  'ignore': 0}},
        _post('wildcard.ingest.match', {'address': '1234599',
                                        'message': 'Wildcard match',
                                        'datetime': T0, 'source': 'CT'}),
        _post('wildcard.ingest.exact_wins', {'address': '1234567',
                                             'message': 'Exact match',
                                             'datetime': T0 + 1,
                                             'source': 'CT'}),
        _get('wildcard.read.match', '/api/messages/6', contract='C3'),
        _get('wildcard.read.exact_wins', '/api/messages/7', contract='C3'),
        {'id': 'wildcard.capcodes.list', 'contract': 'C3', 'as': 'apikey',
         'method': 'GET', 'path': '/api/capcodes'},
        {'id': 'wildcard.capcode.export', 'contract': 'C4', 'as': 'apikey',
         'method': 'POST', 'path': '/api/capcodeExport', 'json': {}},
    ],
}

READ = {
    'name': 'read',
    'steps': [
        _refresh('read.refresh'),
        _get('read.list.default', '/api/messages'),
        _get('read.list.limit2_page2', '/api/messages?limit=2&page=2'),
        # Same request as read.list.default. A different answer shows
        # that state leaks between requests.
        _get('read.list.state_leak', '/api/messages'),
        _get('read.list.limit_over_max', '/api/messages?limit=1000'),
        _get('read.list.page_past_end', '/api/messages?page=999'),
        _get('read.list.page_zero', '/api/messages?page=0'),
        _get('read.id.exists', '/api/messages/1'),
        _get('read.id.missing', '/api/messages/9999'),
        _get('read.id.ignored_capcode', '/api/messages/5'),
        _get('read.search.term', '/api/messageSearch?q=Test'),
        _get('read.search.no_hit', '/api/messageSearch?q=zzzznothere'),
        _get('read.search.agency', '/api/messageSearch?agency=FIRE'),
        _get('read.search.address', '/api/messageSearch?address=1234568'),
        _get('read.search.alias', '/api/messageSearch?alias=3'),
        _get('read.search.limit2_page2',
             '/api/messageSearch?q=Test&limit=2&page=2'),
    ],
}

HIDE_CAPCODE = {
    'name': 'hidecapcode',
    'settings': {'messages.HideCapcode': True},
    'steps': [
        _refresh('hidecapcode.refresh'),
        _get('hidecapcode.list.anon', '/api/messages'),
        _get('hidecapcode.list.user', '/api/messages', role='user'),
        _get('hidecapcode.list.admin', '/api/messages', role='admin'),
        _get('hidecapcode.id.anon', '/api/messages/1'),
        _get('hidecapcode.id.admin', '/api/messages/1', role='admin'),
        _get('hidecapcode.id.missing.anon', '/api/messages/9999'),
        _get('hidecapcode.search.anon', '/api/messageSearch?q=Test'),
    ],
}

API_SECURITY = {
    'name': 'apisecurity',
    'settings': {'messages.apiSecurity': True},
    'steps': [
        _refresh('apisecurity.refresh'),
        _get('apisecurity.list.anon', '/api/messages'),
        _get('apisecurity.list.badkey', '/api/messages', role='badkey'),
        _get('apisecurity.list.apikey', '/api/messages', role='apikey'),
        _get('apisecurity.list.user', '/api/messages', role='user'),
        _get('apisecurity.id.anon', '/api/messages/1'),
        _get('apisecurity.search.anon', '/api/messageSearch?q=Test'),
    ],
}

PDW_MODE = {
    'name': 'pdwmode',
    'settings': {'messages.pdwMode': True},
    'steps': [
        _refresh('pdwmode.refresh'),
        _post('pdwmode.ingest.unknown_capcode', {'address': '7654321',
                                                 'message': 'No alias',
                                                 'datetime': T0,
                                                 'source': 'CT'}),
        _get('pdwmode.list.anon', '/api/messages'),
        _get('pdwmode.list.admin', '/api/messages', role='admin'),
        _get('pdwmode.id.unknown_capcode.anon', '/api/messages/6'),
        _get('pdwmode.id.known_capcode.anon', '/api/messages/1'),
        _get('pdwmode.id.ignored_capcode.anon', '/api/messages/5'),
        _get('pdwmode.search.anon', '/api/messageSearch?q=Test'),
    ],
}

PDW_ADMIN_SHOW = {
    'name': 'pdwmode_adminshow',
    'settings': {'messages.pdwMode': True, 'messages.adminShow': True},
    'steps': [
        _refresh('pdwadmin.refresh'),
        _post('pdwadmin.ingest.unknown_capcode', {'address': '7654321',
                                                  'message': 'No alias',
                                                  'datetime': T0,
                                                  'source': 'CT'}),
        _get('pdwadmin.list.anon', '/api/messages'),
        _get('pdwadmin.list.admin', '/api/messages', role='admin'),
    ],
}

GROUPS = [INGEST, WILDCARD, READ, HIDE_CAPCODE, API_SECURITY, PDW_MODE,
          PDW_ADMIN_SHOW]
