"""Admin pages: landing, aliases (capcodes), users.

Legacy: AngularJS pages calling the JSON admin API. Now plain forms
with CSRF tokens. Only an active admin session may use these pages
(legacy isAdminGUI); others are sent to '/'.
"""

import functools
import logging

from django.contrib import messages
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from accounts.models import ApiKey, User
from paging import capcodes_csv, queries, settings_store
from paging.models import Capcode
from plugins import runner
from web import admin_forms, settings_forms
from web.sanitize import clean_html
from web.views import page_context

log = logging.getLogger(__name__)
MAX_IMPORT_BYTES = 2 * 1024 * 1024


def admin_required(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        user = request.user
        if not (user.is_authenticated and user.is_active and
                user.role == User.ROLE_ADMIN):
            return redirect('/')
        return view(request, *args, **kwargs)
    return never_cache(wrapper)


def _render(request, template, title, **extra):
    context = page_context(request, title)
    context['nav_active'] = 'admin'
    context['refresh_required'] = context['settings_values'][
        'aliases.refreshRequired']
    context.update(extra)
    return render(request, template, context)


def _selected_ids(request):
    ids = []
    for value in request.POST.getlist('selected'):
        if value.isdigit():
            ids.append(int(value))
    return ids


# -- landing ------------------------------------------------------------------

@admin_required
@require_http_methods(['GET', 'HEAD'])
def admin_home(request):
    return _render(request, 'web/admin/home.html', 'Admin')


# -- aliases ------------------------------------------------------------------

def _aliases_page(request, import_results=None, import_error=None):
    return _render(request, 'web/admin/aliases.html', 'Admin',
                   aliases=capcodes_csv.sorted_capcodes(),
                   import_results=import_results, import_error=import_error)


@admin_required
@require_http_methods(['GET', 'HEAD'])
def aliases(request):
    return _aliases_page(request)


@admin_required
@require_POST
def aliases_delete(request):
    ids = _selected_ids(request)
    deleted, _ = Capcode.objects.filter(pk__in=ids).delete()
    if deleted:
        settings_store.set_value('aliases.refreshRequired', True)
    messages.success(request, 'Deleted %d aliases' % len(ids))
    return redirect('/admin/aliases')


@admin_required
@require_POST
def aliases_refresh(request):
    changed = queries.refresh_aliases()
    settings_store.set_value('aliases.refreshRequired', False)
    log.info('Alias refresh: %d messages changed', changed)
    messages.success(request, 'Aliases refreshed: %d messages updated'
                     % changed)
    return redirect(request.POST.get('back') if
                    request.POST.get('back', '').startswith('/admin/')
                    else '/admin/aliases')


@admin_required
@require_http_methods(['GET', 'HEAD'])
def aliases_export(request):
    response = HttpResponse(capcodes_csv.export_csv() + '\n',
                            content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="export.csv"'
    return response


@admin_required
@require_POST
def aliases_import(request):
    upload = request.FILES.get('importcsv')
    if upload is None:
        return _aliases_page(request, import_error='Choose a CSV file.')
    if upload.size > MAX_IMPORT_BYTES:
        return _aliases_page(request,
                             import_error='The file is larger than 2 MB.')
    try:
        text = upload.read().decode('utf-8-sig')
        rows = capcodes_csv.read_import(text)
    except (UnicodeDecodeError, capcodes_csv.CsvImportError) as err:
        reason = str(err) if isinstance(err, capcodes_csv.CsvImportError) \
            else 'The file is not UTF-8 text.'
        return _aliases_page(request, import_error='Failed to parse CSV '
                             'file: ' + reason)
    results = []
    changed = False
    for row in rows:
        address = row.get('address', '')
        instance = Capcode.objects.filter(address=address.strip()).first()
        form, pluginconf = admin_forms.import_row_form(row, instance)
        if not form.is_valid():
            errors = '; '.join('%s: %s' % (k, ', '.join(v)) for k, v in
                               form.errors.items())
            results.append((address, row.get('alias', ''),
                            'failed: ' + errors))
            continue
        with transaction.atomic():
            capcode = form.save(commit=False)
            if pluginconf is not None:
                capcode.pluginconf = pluginconf
            capcode.save()
        changed = True
        results.append((address, capcode.alias,
                        'updated' if instance else 'created'))
    if changed:
        settings_store.set_value('aliases.refreshRequired', True)
    return _aliases_page(request, import_results=results)


@admin_required
@require_http_methods(['GET', 'HEAD', 'POST'])
def alias_detail(request, alias_id=None):
    instance = None
    if alias_id is not None:
        instance = get_object_or_404(Capcode, pk=alias_id)
    initial = {}
    if instance is None and request.GET.get('address'):
        # Messages page popover: "Create Alias" for an address.
        initial['address'] = request.GET['address'][:255]
    form = admin_forms.AliasForm(request.POST or None, instance=instance,
                                 initial=initial)
    if request.method == 'POST':
        if form.is_valid():
            capcode = form.save()
            messages.success(request, 'Alias saved!')
            return redirect('/admin/aliases/%d' % capcode.id)
        messages.error(request, 'Error saving alias')
    return _render(request, 'web/admin/alias_detail.html', 'Admin',
                   form=form, alias=instance,
                   existing=getattr(form, 'existing_alias', None),
                   templates=settings_store.get('aliases.templates'))


@admin_required
@require_POST
def alias_delete(request, alias_id):
    capcode = get_object_or_404(Capcode, pk=alias_id)
    capcode.delete()
    settings_store.set_value('aliases.refreshRequired', True)
    messages.success(request, 'Alias deleted')
    return redirect('/admin/aliases')


# -- users --------------------------------------------------------------------

@admin_required
@require_http_methods(['GET', 'HEAD'])
def users(request):
    return _render(request, 'web/admin/users.html', 'Admin',
                   users=User.objects.order_by('id'))


def _check_delete(request, user):
    """Return an error text, or None if the user may be deleted."""
    if user.pk == request.user.pk:
        return 'You cannot delete your own account.'
    if user.role == User.ROLE_ADMIN and user.is_active and \
            admin_forms.last_active_admin(user):
        return 'You cannot delete the last active admin.'
    return None


@admin_required
@require_POST
def users_delete(request):
    ids = _selected_ids(request)
    with transaction.atomic():
        targets = list(User.objects.filter(pk__in=ids))
        for user in targets:
            error = _check_delete(request, user)
            if error:
                messages.error(request, '%s (%s)' % (error, user.username))
                return redirect('/admin/users')
        for user in targets:
            user.delete()
    messages.success(request, 'Deleted %d users' % len(targets))
    return redirect('/admin/users')


@admin_required
@require_http_methods(['GET', 'HEAD', 'POST'])
def user_detail(request, user_id=None):
    instance = None
    if user_id is not None:
        instance = get_object_or_404(User, pk=user_id)
    form = admin_forms.UserAdminForm(request.POST or None, instance=instance,
                                     acting_user=request.user)
    if request.method == 'POST':
        if form.is_valid():
            user = form.save()
            messages.success(request, 'User saved!')
            return redirect('/admin/users/%d' % user.id)
        messages.error(request, 'Error saving user')
    password_form = admin_forms.AdminPasswordForm(instance) \
        if instance else None
    return _render(request, 'web/admin/user_detail.html', 'Admin',
                   form=form, target=instance, password_form=password_form)


@admin_required
@require_POST
def user_delete(request, user_id):
    user = get_object_or_404(User, pk=user_id)
    error = _check_delete(request, user)
    if error:
        messages.error(request, error)
        return redirect('/admin/users/%d' % user.id)
    user.delete()
    messages.success(request, 'User deleted')
    return redirect('/admin/users')


@admin_required
@require_POST
def user_password(request, user_id):
    user = get_object_or_404(User, pk=user_id)
    form = admin_forms.AdminPasswordForm(user, request.POST)
    if form.is_valid():
        form.save()
        messages.success(request, 'Password reset for %s' % user.username)
        return redirect('/admin/users/%d' % user.id)
    for errors in form.errors.values():
        for error in errors:
            messages.error(request, error)
    return redirect('/admin/users/%d' % user.id)


# -- settings -----------------------------------------------------------------

def _settings_page(request, form, new_key=None, errors=()):
    values = settings_store.get_all()
    plugin_rows = []
    confs = values['plugins']
    for plugin in runner.BEFORE + runner.AFTER:
        conf = confs.get(plugin.name) if isinstance(
            confs.get(plugin.name), dict) else {}
        items = []
        for item in plugin.config:
            value = conf.get(item['name'])
            if item.get('type') == 'select' and isinstance(value, dict):
                value = value.get('value')
            items.append({
                'item': item,
                'name': settings_forms.plugin_field(plugin.name,
                                                    item['name']),
                'value': '' if item.get('type') == 'password' else value,
                'has_value': bool(value),
            })
        plugin_rows.append({'plugin': plugin,
                            'enabled': bool(conf.get('enable')),
                            'enable_name': settings_forms.plugin_field(
                                plugin.name, 'enable'),
                            'items': items})
    modes = {True: 'highlight', 'true': 'highlight', 'replace': 'replace'}
    replace_rows = [dict(r, mode=modes.get(r.get('highlight'), ''))
                    for r in values['messages.replaceText']
                    if isinstance(r, dict)]
    return _render(request, 'web/admin/settings.html', 'Admin', form=form,
                   replace_rows=replace_rows,
                   templates=values['aliases.templates'],
                   plugin_rows=plugin_rows, keys=ApiKey.objects.order_by(
                       'name', 'id'), new_key=new_key, errors=errors)


@admin_required
@require_http_methods(['GET', 'HEAD', 'POST'])
def settings_page(request):
    if request.method != 'POST':
        return _settings_page(request, settings_forms.SettingsForm())
    form = settings_forms.SettingsForm(request.POST)
    replace_text, rt_errors = settings_forms.parse_replace_text(request.POST)
    templates, tpl_errors = settings_forms.parse_templates(request.POST)
    plugins, plugin_errors = settings_forms.parse_plugins(
        request.POST, settings_store.get('plugins'))
    errors = rt_errors + tpl_errors + plugin_errors
    if not form.is_valid() or errors:
        messages.error(request, 'Error saving settings')
        return _settings_page(request, form, errors=errors)
    with transaction.atomic():
        for key, value in form.values().items():
            settings_store.set_value(key, value)
        settings_store.set_value('messages.replaceText', replace_text)
        settings_store.set_value('aliases.templates', templates)
        settings_store.set_value('plugins', plugins)
    messages.success(request, 'Settings saved!')
    return redirect('/admin/settings')


@admin_required
@require_POST
def api_key_new(request):
    name = request.POST.get('name', '').strip()[:100]
    scope = request.POST.get('scope')
    if not name or scope not in (ApiKey.SCOPE_INGEST, ApiKey.SCOPE_ADMIN):
        messages.error(request, 'A key needs a name and a scope.')
        return redirect('/admin/settings')
    _key, raw = ApiKey.objects.create_key(name, scope)
    log.info('API key %r (%s) created by %s', name, scope,
             request.user.username)
    # Shown once, in this response only (never stored or redirected).
    return _settings_page(request, settings_forms.SettingsForm(),
                          new_key={'name': name, 'scope': scope,
                                   'raw': raw})


@admin_required
@require_POST
def api_key_delete(request, key_id):
    key = get_object_or_404(ApiKey, pk=key_id)
    key.delete()
    log.info('API key %r deleted by %s', key.name, request.user.username)
    messages.success(request, 'API key deleted')
    return redirect('/admin/settings')


@admin_required
@require_POST
def popup_preview(request):
    """Return the sanitised popup HTML, as the Messages page shows it."""
    return JsonResponse({'html': clean_html(
        request.POST.get('html', '')[:20000])})
