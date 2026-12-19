"""Read and write PagerMon settings stored in the database.

Only the keys in DEFAULTS exist. The defaults are the legacy
config/default.json values, so a new install behaves as legacy did
(the contract fixtures depend on messages.replaceText, for example).

Secrets are not settings: they come from the environment or the data
directory (see pagermon/settings.py).
"""

import copy

from paging.models import Setting

DEFAULTS = {
    'global.monitorName': 'PagerMon',
    'global.loglevel': 'info',
    'global.searchLocation': 'bottom',
    'global.frontPopupEnable': False,
    'global.frontPopupTitle': '',
    'global.frontPopupContent': '',
    'messages.maxLimit': 120,
    'messages.defaultLimit': 20,
    'messages.duplicateFiltering': True,
    'messages.duplicateLimit': 10,
    'messages.duplicateTime': 60,
    # D25: compare duplicates after this JS regex replace (first match);
    # the stored text is not changed. Empty: exact compare (legacy).
    'messages.duplicateKeyRegex': '',
    'messages.duplicateKeyReplace': '',
    # D26: 'address' compares with recent pages on the same capcode
    # (legacy); 'all' compares with recent pages on all capcodes.
    'messages.duplicateScope': 'address',
    'messages.replaceText': [
        {'match': 'firecall', 'replace': 'This is a call about fires'},
        {'match': 'alert', 'highlight': True, 'replace': ''},
    ],
    'messages.pdwMode': False,
    'messages.adminShow': False,
    'messages.HideCapcode': False,
    'messages.HideSource': False,
    'messages.apiSecurity': False,
    'messages.iconsize': '',
    'auth.registration': False,
    'plugins': {},
    # Next copy number per after plugin ({'Telegram': 3}). Numbers are
    # never used again (docs/PLUGINS.md, copies).
    'plugins.nextCopy': {},
    # Alias templates: [{name, agency, icon, color, filter}] (legacy
    # config aliases.templates).
    'aliases.templates': [],
    # Set when capcodes change; the admin pages then offer "Refresh
    # Aliases" (legacy config database.aliasRefreshRequired).
    'aliases.refreshRequired': False,
}


class UnknownSetting(KeyError):
    pass


def get(key):
    """Return one setting value (a deep copy, safe to change)."""
    if key not in DEFAULTS:
        raise UnknownSetting(key)
    row = Setting.objects.filter(key=key).first()
    value = row.value if row is not None else DEFAULTS[key]
    return copy.deepcopy(value)


def get_all():
    """Return all settings as a dict of key -> value."""
    values = copy.deepcopy(DEFAULTS)
    for row in Setting.objects.filter(key__in=DEFAULTS):
        values[row.key] = row.value
    return values


def set_value(key, value):
    """Store one setting. The type must match the default's type."""
    if key not in DEFAULTS:
        raise UnknownSetting(key)
    expected = type(DEFAULTS[key])
    # bool is a subclass of int; do not accept True for an int setting.
    if type(value) is not expected:
        raise TypeError('%s must be %s, not %s'
                        % (key, expected.__name__, type(value).__name__))
    Setting.objects.update_or_create(key=key, defaults={'value': value})
