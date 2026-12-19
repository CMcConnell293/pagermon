"""Settings page: form for the scalar settings and parsers for the tables
(text matching, alias templates) and the plugin settings.

Table rows are posted as '<prefix>-<n>-<field>'; admin.js numbers the
rows in their shown order before the form is sent.
"""

import re

from django import forms

from accounts.forms import BootstrapMixin
from paging import settings_store
from plugins import runner
from plugins.jsregex import compile_js
from web.admin_forms import COLOUR_RE, ICON_RE
from web.sanitize import clean_html

MAX_ROWS = 200
ROW_RE = re.compile(r'^(rt|tpl)-(\d{1,4})-([a-z]+)$')

# (setting key, form field)
FIELDS = [
    ('global.monitorName', forms.CharField(
        label='Monitor Name', max_length=100, required=False)),
    ('global.searchLocation', forms.ChoiceField(
        label='Homepage Search Bar Location',
        choices=[('top', 'Top'), ('bottom', 'Bottom')])),
    ('global.frontPopupEnable', forms.BooleanField(
        label='Enable One Time Modal', required=False)),
    ('global.frontPopupTitle', forms.CharField(
        label='Modal Title', max_length=200, required=False)),
    ('global.frontPopupContent', forms.CharField(
        label='Modal Content', max_length=20000, required=False,
        widget=forms.Textarea(attrs={'rows': 6}))),
    ('messages.maxLimit', forms.IntegerField(
        label='Max limit per page', min_value=1, max_value=1000)),
    ('messages.defaultLimit', forms.IntegerField(
        label='Default limit per page', min_value=1, max_value=1000)),
    ('messages.iconsize', forms.ChoiceField(
        label='Icon Size', required=False,
        choices=[('small', 'Small'), ('normal', 'Normal'), ('', '')])),
    ('messages.duplicateFiltering', forms.BooleanField(
        label='Duplicate filtering', required=False)),
    ('messages.duplicateLimit', forms.IntegerField(
        label='Duplicate message limit', min_value=0, max_value=100000,
        required=False)),
    ('messages.duplicateTime', forms.IntegerField(
        label='Duplicate time limit', min_value=0, max_value=604800,
        required=False)),
    ('messages.duplicateScope', forms.ChoiceField(
        label='Duplicate scope',
        choices=[('address', 'Same capcode'), ('all', 'All capcodes')])),
    # strip=False: a leading or trailing space is part of a regex.
    ('messages.duplicateKeyRegex', forms.CharField(
        label='Duplicate key regex', max_length=500, required=False,
        strip=False)),
    ('messages.duplicateKeyReplace', forms.CharField(
        label='Duplicate key replace', max_length=500, required=False,
        strip=False)),
    ('messages.pdwMode', forms.BooleanField(
        label='PDW mode', required=False)),
    ('messages.adminShow', forms.BooleanField(
        label='PDW Mode - Admin Disable', required=False)),
    ('messages.HideCapcode', forms.BooleanField(
        label='Hide Capcodes', required=False)),
    ('messages.HideSource', forms.BooleanField(
        label='Hide Source', required=False)),
    ('messages.apiSecurity', forms.BooleanField(
        label='Enable Secure Mode', required=False)),
    ('auth.registration', forms.BooleanField(
        label='User Registration', required=False)),
]


def field_name(key):
    return key.replace('.', '__')


class SettingsForm(BootstrapMixin, forms.Form):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        values = settings_store.get_all()
        for key, field in FIELDS:
            field = field.__class__(**_field_kwargs(field))
            field.initial = values[key]
            self.fields[field_name(key)] = field
        self.style_fields()
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.pop('class', None)

    def field(self, key):
        return self[field_name(key)]

    def clean(self):
        cleaned = super().clean()
        top = cleaned.get(field_name('messages.maxLimit'))
        default = cleaned.get(field_name('messages.defaultLimit'))
        if top and default and default > top:
            self.add_error(field_name('messages.defaultLimit'),
                           'Must not be more than the max limit.')
        no_window = not (
            cleaned.get(field_name('messages.duplicateLimit')) or
            cleaned.get(field_name('messages.duplicateTime')))
        if cleaned.get(field_name('messages.duplicateScope')) == 'all' and \
                no_window:
            self.add_error(field_name('messages.duplicateScope'),
                           'Set a duplicate message limit or time limit '
                           'to use all capcodes.')
        pattern = cleaned.get(field_name('messages.duplicateKeyRegex'))
        if pattern:
            try:
                compile_js(pattern)
            except re.error as err:
                self.add_error(field_name('messages.duplicateKeyRegex'),
                               'Bad regex: %s' % err)
            if no_window:
                self.add_error(field_name('messages.duplicateKeyRegex'),
                               'Set a duplicate message limit or time limit '
                               'to use a key regex.')
        return cleaned

    def values(self):
        """Return {setting key: value} with the types of the defaults."""
        out = {}
        for key, _field in FIELDS:
            value = self.cleaned_data.get(field_name(key))
            if isinstance(settings_store.DEFAULTS[key], int) and \
                    not isinstance(settings_store.DEFAULTS[key], bool):
                value = value or 0
            if key == 'global.frontPopupContent':
                value = clean_html(value)
            out[key] = value if value is not None else ''
        return out


def _field_kwargs(field):
    """Copy a field definition (forms fields are not reusable)."""
    kwargs = {'label': field.label, 'required': field.required,
              'widget': field.widget.__class__(attrs=dict(
                  field.widget.attrs))}
    for attr in ('max_length', 'min_value', 'max_value'):
        if getattr(field, attr, None) is not None:
            kwargs[attr] = getattr(field, attr)
    if isinstance(field, forms.ChoiceField):
        kwargs['choices'] = field.choices
    if isinstance(field, forms.CharField):
        kwargs['strip'] = field.strip
    return kwargs


def parse_rows(post, prefix):
    """Return the posted table rows for a prefix, in order."""
    rows = {}
    for name, value in post.items():
        match = ROW_RE.match(name)
        if match and match.group(1) == prefix:
            rows.setdefault(int(match.group(2)), {})[match.group(3)] = \
                value.strip()
    return [rows[n] for n in sorted(rows)][:MAX_ROWS]


def parse_replace_text(post):
    """Text/regex matching rows. Legacy modes: label (no key), highlight
    (True), replace ('replace'). Rows without a match are dropped."""
    out, errors = [], []
    for row in parse_rows(post, 'rt'):
        if row.get('delete') or not row.get('match'):
            continue
        item = {'match': row['match'][:500],
                'replace': row.get('replace', '')[:500]}
        mode = row.get('mode', '')
        if mode == 'highlight':
            item['highlight'] = True
        elif mode == 'replace':
            item['highlight'] = 'replace'
        elif mode:
            errors.append('Unknown mode %r' % mode)
        out.append(item)
    return out, errors


def parse_templates(post):
    out, errors = [], []
    for row in parse_rows(post, 'tpl'):
        if row.get('delete'):
            continue
        name = row.get('name', '')[:100]
        agency = row.get('agency', '')[:100]
        icon = row.get('icon', '')
        color = row.get('color', '')
        if not (name or agency or icon or color):
            continue
        if not (name and agency and icon and color):
            errors.append('Template "%s": name, agency, icon and color are '
                          'all required.' % name)
            continue
        if not ICON_RE.match(icon) or not COLOUR_RE.match(color):
            errors.append('Template "%s": bad icon or color.' % name)
            continue
        out.append({'name': name, 'agency': agency, 'icon': icon,
                    'color': color, 'filter': bool(row.get('filter'))})
    return out, errors


def field_token(key):
    """Instance key -> the part of a field name: 'Telegram#2' ->
    'Telegram-2'. '#' is not safe in HTML ids and CSS selectors."""
    return key.replace(runner.COPY_SEP, '-')


def plugin_field(key, item):
    return 'plugin__%s__%s' % (field_token(key), item)


# Posted markers of copies on the settings page:
#   plugin__Telegram-2__present     a saved copy
#   plugin__Telegram-new3__present  a new copy (added with '+')
COPY_MARK_RE = re.compile(r'^plugin__([A-Za-z]+)-(new)?(\d{1,3})__present$')


def _parse_instance(post, plugin, key, conf, errors):
    """Read one plugin instance from the form into conf."""
    conf['enable'] = bool(post.get(plugin_field(key, 'enable')))
    for item in plugin.config:
        name = plugin_field(key, item['name'])
        kind = item.get('type')
        raw = post.get(name, '')
        if kind == 'checkbox':
            conf[item['name']] = bool(raw)
        elif kind == 'select':
            options = {o['value']: o for o in item['options']}
            conf[item['name']] = dict(options[raw]) if raw in options \
                else None
        elif kind == 'password':
            if raw:
                conf[item['name']] = raw[:1000]
        else:
            conf[item['name']] = raw.strip()[:1000]
        if conf['enable'] and item.get('required') and \
                not conf.get(item['name']):
            errors.append('%s: %s is required.'
                          % (runner.copy_title(key, conf),
                             item.get('label')))


def parse_plugins(post, current, next_copy):
    """Merge posted plugin settings into the current ones. Keys of other
    or removed plugins are kept. An empty password keeps the old one.

    Returns (plugins, next_copy, deleted keys, errors). A new copy gets
    its number here, from next_copy, never from the browser."""
    out = {name: dict(conf) for name, conf in current.items()
           if isinstance(conf, dict)}
    next_copy = dict(next_copy)
    errors = []
    deleted = []
    for plugin in runner.BEFORE + runner.AFTER:
        conf = out.setdefault(plugin.name, {})
        _parse_instance(post, plugin, plugin.name, conf, errors)

    saved, new = [], []
    for field in sorted(post):
        match = COPY_MARK_RE.match(field)
        if match is None or match.group(1) not in runner.AFTER_NAMES:
            continue
        name, is_new, number = match.group(1), match.group(2), \
            int(match.group(3))
        token = '%s-%s%d' % (name, is_new or '', number)
        if is_new:
            new.append((name, number, token))
        else:
            key = runner.copy_key(name, number)
            if runner.split_key(key) is not None and key in out:
                saved.append((name, key, token))

    for name, key, token in saved:
        plugin = runner.REGISTRY[name]
        if post.get('plugin__%s__delete' % token):
            del out[key]
            deleted.append(key)
            continue
        conf = out[key]
        _parse_instance_token(post, plugin, key, token, conf, errors)

    for name, _number, token in sorted(new):
        plugin = runner.REGISTRY[name]
        if len(_copy_numbers(name, out)) >= runner.MAX_COPIES:
            errors.append('%s: at most %d copies.'
                          % (name, runner.MAX_COPIES))
            continue
        number = _next_number(name, out, next_copy)
        if number is None:
            errors.append('%s: no free copy number.' % name)
            continue
        key = runner.copy_key(name, number)
        next_copy[name] = number + 1
        conf = out[key] = {}
        _parse_instance_token(post, plugin, key, token, conf, errors)
    return out, next_copy, deleted, errors


def _copy_numbers(name, plugins):
    numbers = []
    for key in plugins:
        parts = runner.split_key(key)
        if parts and parts[0] == name and parts[1] is not None:
            numbers.append(parts[1])
    return numbers


def _next_number(name, plugins, next_copy):
    """The next copy number: above every number used before. None when
    the numbers (max 999) are used up."""
    try:
        number = max(2, int(next_copy.get(name) or 2))
    except (TypeError, ValueError):
        number = 2
    number = max([number] + [n + 1 for n in _copy_numbers(name, plugins)])
    return number if number <= 999 else None


def _parse_instance_token(post, plugin, key, token, conf, errors):
    """As _parse_instance, but the fields use the posted token (a new
    copy has no key in the browser). Also reads the label."""
    copied = {k: v for k, v in post.items()
              if k.startswith('plugin__%s__' % token)}
    renamed = {'plugin__%s__%s' % (field_token(key), k.split('__', 2)[2]): v
               for k, v in copied.items()}
    label = ' '.join(str(post.get('plugin__%s__label' % token, ''))
                     .split())[:runner.LABEL_MAX]
    if label:
        conf[runner.COPY_LABEL] = label
    else:
        conf.pop(runner.COPY_LABEL, None)
    _parse_instance(renamed, plugin, key, conf, errors)
