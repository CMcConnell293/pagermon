"""Forms for the admin pages (aliases, users)."""

import json
import urllib.parse

from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import SetPasswordForm

from accounts.forms import BootstrapMixin
from accounts.models import User
from paging import alias_source, settings_store
from paging.alias_source import COLOUR_RE, ICON_RE
from paging.models import AliasSource, Capcode
from plugins import runner


def plugin_field_name(key, item):
    """'Telegram#2' -> 'plugin__Telegram-2__chat' ('#' is not safe in
    HTML ids). The same names as web.settings_forms.plugin_field."""
    return 'plugin__%s__%s' % (key.replace(runner.COPY_SEP, '-'), item)


class AliasForm(BootstrapMixin, forms.ModelForm):
    """Capcode form. Per-alias plugin settings are extra fields
    'plugin__<Plugin>__<name>' for the plugins that are enabled."""

    ignore = forms.BooleanField(required=False, label='Filter Alias')

    class Meta:
        model = Capcode
        fields = ['address', 'agency', 'icon', 'color', 'alias', 'ignore']

    def __init__(self, *args, for_import=False, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('agency', 'icon', 'alias'):
            self.fields[name].required = True
        if for_import:
            # Legacy import: only address and alias are required.
            self.fields['agency'].required = False
        self.fields['color'].required = False
        self.fields['icon'].widget = forms.TextInput()
        self.fields['agency'].widget = forms.TextInput()
        self.fields['alias'].widget = forms.TextInput()
        self.fields['color'].widget = forms.TextInput()
        if self.instance.from_source:
            # The alias source controls these; posted values are not used.
            for name in ('address',) + alias_source.FIELDS:
                self.fields[name].disabled = True
                self.fields[name].required = False
        self.plugin_sections = []
        # An import must not reset the per-alias plugin settings.
        enabled = {} if for_import else settings_store.get('plugins')
        current = (self.instance.pluginconf or {}) if self.instance else {}
        # Only after plugins have alias settings; one section for each
        # enabled instance (the plugin and its copies).
        for plugin, key, conf in runner.after_instances(enabled):
            if not plugin.alias_config or not conf.get('enable'):
                continue
            values = current.get(key) or {}
            if not isinstance(values, dict):
                values = {}
            names = []
            for item in plugin.alias_config:
                name = plugin_field_name(key, item['name'])
                self.fields[name] = self._plugin_field(item, values)
                names.append(name)
            self.plugin_sections.append(
                (plugin, key, runner.copy_title(key, conf), names))
        self.style_fields()
        for name in self.fields:
            if isinstance(self.fields[name].widget, forms.CheckboxInput):
                self.fields[name].widget.attrs.pop('class', None)

    @staticmethod
    def _plugin_field(item, values):
        value = values.get(item['name'])
        label = item.get('label') or item['name']
        help_text = item.get('description', '')
        kind = item.get('type')
        if kind == 'checkbox':
            return forms.BooleanField(required=False, label=label,
                                      initial=bool(value),
                                      help_text=help_text)
        if kind == 'select':
            choices = [(o['value'], o['text']) for o in item['options']]
            if '' not in dict(choices):
                # Unset, as legacy: the plugin then uses its default.
                choices.insert(0, ('', ''))
            if isinstance(value, dict):
                value = value.get('value')
            return forms.ChoiceField(required=False, label=label,
                                     choices=choices, initial=value,
                                     help_text=help_text)
        if kind == 'number':
            return forms.IntegerField(required=False, label=label,
                                      initial=value, help_text=help_text)
        return forms.CharField(required=False, label=label, initial=value,
                               max_length=1000, help_text=help_text)

    def clean_address(self):
        address = self.cleaned_data['address'].strip()
        if self.instance.from_source:
            return address
        clash = Capcode.objects.filter(address=address)
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        existing = clash.first()
        if existing is not None:
            self.existing_alias = existing
            raise forms.ValidationError('Address already exists!')
        return address

    def clean_color(self):
        colour = (self.cleaned_data.get('color') or '').strip()
        if colour and not COLOUR_RE.match(colour):
            raise forms.ValidationError(
                'Use a # colour code (#c00000) or a colour name (red).')
        return colour or None

    def clean_icon(self):
        icon = self.cleaned_data['icon'].strip()
        if not ICON_RE.match(icon):
            raise forms.ValidationError(
                'Use a Font Awesome icon name, for example: fire')
        return icon

    def save(self, commit=True):
        capcode = super().save(commit=False)
        conf = dict(capcode.pluginconf or {})
        for plugin, key, _title, _names in self.plugin_sections:
            values = conf.get(key)
            values = dict(values) if isinstance(values, dict) else {}
            for item in plugin.alias_config:
                value = self.cleaned_data.get(
                    plugin_field_name(key, item['name']))
                if item.get('type') == 'select':
                    options = {o['value']: o for o in item['options']}
                    value = dict(options[value]) if value in options \
                        else None
                values[item['name']] = value
            conf[key] = values
        capcode.pluginconf = conf
        if commit:
            self.write(capcode)
            alias_source.aliases_changed()
        return capcode

    def write(self, capcode):
        """Save only the fields of this form. A sync can change the other
        fields between the read and the save."""
        if capcode.pk is None:
            capcode.save()
            return
        fields = ['ignore', 'pluginconf']
        if not capcode.from_source:
            fields += ['address'] + list(alias_source.FIELDS)
            if 'address' in self.changed_data:
                # What the source sent was for the old address.
                capcode.source_data = None
                fields.append('source_data')
        capcode.save(update_fields=fields)


class AliasSourceForm(BootstrapMixin, forms.ModelForm):
    """The server that this server gets aliases from (D28)."""

    apikey = forms.CharField(
        label='API key', max_length=200, required=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))
    interval = forms.IntegerField(label='Check every (minutes)',
                                  min_value=1, max_value=1440, initial=5)

    class Meta:
        model = AliasSource
        fields = ['url', 'apikey', 'interval', 'enabled']
        labels = {'url': 'Source server URL', 'enabled': 'Enable'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.old_url = self.instance.url
        self.old_key = self.instance.apikey
        self.style_fields()
        self.fields['enabled'].widget.attrs.pop('class', None)

    def clean_url(self):
        url = self.cleaned_data['url'].strip().rstrip('/')
        try:
            parts = urllib.parse.urlsplit(url)
            port_ok = parts.port is None or parts.port > 0
        except ValueError:
            parts, port_ok = None, False
        if not port_ok or parts.scheme not in ('http', 'https') or \
                not parts.hostname or parts.username or parts.query or \
                parts.fragment or not url.isascii() or \
                any(c <= ' ' for c in url):
            raise forms.ValidationError(
                'Use the address of the other server, for example '
                'https://pager.example.org')
        return url

    def clean_apikey(self):
        key = self.cleaned_data['apikey'].strip()
        if not key.isascii() or not (key + 'x').isprintable() or ' ' in key:
            raise forms.ValidationError('This is not an API key.')
        return key

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get('apikey') and 'apikey' not in self.errors:
            # An empty field keeps the key, but not for another server.
            if self.old_key and cleaned.get('url') == self.old_url:
                cleaned['apikey'] = self.old_key
            else:
                self.add_error('apikey', 'Enter the API key of the source '
                                         'server.')
        return cleaned

    def save(self, commit=True):
        source = super().save(commit=False)
        source.pk = AliasSource.PK
        # Start again with the full list, and stop a run that is active.
        source.etag = source.token = source.last_error = ''
        source.next_check = 0
        if commit:
            source.save()
        return source


class UserAdminForm(BootstrapMixin, forms.ModelForm):
    STATUS_CHOICES = [('active', 'Active'), ('disabled', 'Disabled')]

    status = forms.ChoiceField(choices=STATUS_CHOICES, label='User Status')
    password = forms.CharField(label='Password', widget=forms.PasswordInput,
                               strip=False, required=False)

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'email', 'role']
        labels = {'first_name': 'Given Name', 'last_name': 'Surname',
                  'email': 'Email Address', 'role': 'User Role'}
        error_messages = {
            'username': {'unique': 'Username already exists!'},
            'email': {'unique': 'Email already exists!'},
        }

    def __init__(self, *args, acting_user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.acting_user = acting_user
        self.fields['first_name'].required = True
        self.fields['email'].required = True
        self.fields['role'].choices = [('user', 'User'), ('admin', 'Admin')]
        self.fields['status'].initial = (
            'active' if not self.instance.pk or self.instance.is_active
            else 'disabled')
        if not self.instance.pk:
            self.fields['password'].required = True
        else:
            del self.fields['password']
        self.style_fields()

    def clean_password(self):
        password = self.cleaned_data.get('password')
        if password:
            candidate = User(username=self.cleaned_data.get('username', ''),
                             email=self.cleaned_data.get('email', ''))
            password_validation.validate_password(password, candidate)
        return password

    def clean(self):
        cleaned = super().clean()
        user = self.instance
        if user.pk and self.acting_user and user.pk == self.acting_user.pk:
            if cleaned.get('role') != User.ROLE_ADMIN or \
                    cleaned.get('status') != 'active':
                raise forms.ValidationError(
                    'You cannot remove your own admin role or disable '
                    'your own account.')
        if user.pk and user.role == User.ROLE_ADMIN and user.is_active and (
                cleaned.get('role') != User.ROLE_ADMIN or
                cleaned.get('status') != 'active') and \
                last_active_admin(user):
            raise forms.ValidationError('This is the last active admin.')
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.is_active = self.cleaned_data['status'] == 'active'
        if self.cleaned_data.get('password'):
            user.set_password(self.cleaned_data['password'])
        if commit:
            user.save()
        return user


class AdminPasswordForm(BootstrapMixin, SetPasswordForm):
    """An admin sets a new password for a user (legacy 'Reset Password')."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['new_password1'].label = 'Password:'
        self.fields['new_password2'].label = 'Confirm Password:'
        self.fields['new_password1'].help_text = ''
        self.error_messages['password_mismatch'] = 'Passwords do not match!'
        self.style_fields()


def last_active_admin(user):
    """True if `user` is the only active admin."""
    others = User.objects.filter(role=User.ROLE_ADMIN, is_active=True) \
        .exclude(pk=user.pk)
    return not others.exists()


def import_row_form(row, instance):
    """Validate one CSV import row with the same rules as the page."""
    def pick(key, default):
        value = row.get(key)
        if value in (None, '', 'null'):
            value = getattr(instance, key, None) if instance else None
        return value if value not in (None, '') else default

    data = {
        'address': row.get('address', ''),
        'alias': row.get('alias', ''),
        'agency': pick('agency', ''),
        'icon': pick('icon', 'question'),
        'color': pick('color', 'black'),
        'ignore': row.get('ignore', '0') in ('1', 'true', 'True'),
    }
    form = AliasForm(data, instance=instance, for_import=True)
    pluginconf = row.get('pluginconf')
    if pluginconf not in (None, '', 'null'):
        try:
            parsed = json.loads(pluginconf)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            form.is_valid()
            form.add_error(None, 'pluginconf is not a JSON object')
            return form, None
        return form, parsed
    return form, None
