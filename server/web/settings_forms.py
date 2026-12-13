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


def plugin_field(plugin, item):
    return 'plugin__%s__%s' % (plugin, item)


def parse_plugins(post, current):
    """Merge posted plugin settings into the current ones. Keys of other
    or removed plugins are kept. An empty password keeps the old one."""
    out = {name: dict(conf) for name, conf in current.items()
           if isinstance(conf, dict)}
    errors = []
    for plugin in runner.BEFORE + runner.AFTER:
        conf = out.setdefault(plugin.name, {})
        conf['enable'] = bool(post.get(plugin_field(plugin.name, 'enable')))
        for item in plugin.config:
            name = plugin_field(plugin.name, item['name'])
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
                              % (plugin.name, item.get('label')))
    return out, errors
