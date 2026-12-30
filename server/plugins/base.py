"""Plugin base class and helpers.

A plugin has the same metadata as a legacy plugin JSON file (name,
description, scope, config, aliasConfig), so the settings UI can draw
the same forms and imported legacy settings keep their shape.

Scopes:
  before  run(ctx, config): runs in the request before the message is
          stored. It may change ctx.data, set ctx.ignore, set
          ctx.alias_id, or add work for after commit (ctx.on_store).
          It must not do network I/O.
  after   run(row, config, key=None): runs on the worker pool after the
          message is committed. `row` is a snapshot dict, so a plugin
          never touches the database. `key` is the instance key of a copy
          ('Telegram#2'); the per-alias settings are under that key.
"""

import logging

log = logging.getLogger('plugins')


class PluginError(Exception):
    """A plugin failed. The runner logs it; other plugins still run."""


class BeforeContext(object):

    def __init__(self, data):
        self.data = data
        self.ignore = False
        self.alias_id = None
        self.on_store = []   # list of (name, callable(row), delay seconds)


class Plugin(object):
    name = ''
    description = ''
    scope = ''
    config = []
    alias_config = []

    def run(self, target, config):
        raise NotImplementedError

    def metadata(self):
        return {'name': self.name, 'description': self.description,
                'scope': self.scope, 'config': self.config,
                'aliasConfig': self.alias_config}


def select_value(value, default=None):
    """Legacy stored a select as {'value': .., 'text': ..}."""
    if isinstance(value, dict):
        value = value.get('value')
    if value in (None, ''):
        return default
    return value


def alias_conf(row, name):
    """Return this alias's settings for one plugin (a dict)."""
    conf = (row.get('pluginconf') or {}).get(name)
    return conf if isinstance(conf, dict) else {}


def alias_enabled(row, name):
    return bool(alias_conf(row, name).get('enable'))


def title(row):
    """'agency - alias'. Legacy printed 'null - null' without an alias."""
    parts = [str(row[k]) for k in ('agency', 'alias')
             if row.get(k) not in (None, '', 'null')]
    return ' - '.join(parts) or str(row.get('address', ''))


def text_value(value):
    """Legacy string conversion of a field: None -> 'null'."""
    return 'null' if value is None else str(value)
