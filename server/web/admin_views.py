"""Admin pages: landing, aliases (capcodes), users.

Legacy: AngularJS pages calling the JSON admin API. Now plain forms
with CSRF tokens. Only an active admin session may use these pages
(legacy isAdminGUI); others are sent to '/'.
"""

import datetime
import functools
import logging

from django.contrib import messages
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from accounts.models import ApiKey, User
from paging import alias_source, capcodes_csv, queries, settings_store
from paging.models import AliasSyncEvent, Capcode
from plugins import runner
from web import admin_forms, settings_forms
from web.sanitize import clean_html
from web.views import page_context

log = logging.getLogger(__name__)
MAX_IMPORT_BYTES = 2 * 1024 * 1024
SYNC_EVENTS_SHOWN = 200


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

SYNCED_TEXT = ('the alias source has this address, so the next sync would '
               'make it again. Delete it at the source, or use Filter Alias.')


def _synced(ids):
    """The aliases of these ids that a sync would make again."""
    return Capcode.objects.filter(pk__in=ids, from_source=True,
                                  source_data__isnull=False)


def _aliases_page(request, import_results=None, import_error=None):
    return _render(request, 'web/admin/aliases.html', 'Admin',
                   aliases=capcodes_csv.sorted_capcodes(),
                   source=alias_source.get_source(),
                   import_results=import_results, import_error=import_error)


@admin_required
@require_http_methods(['GET', 'HEAD'])
def aliases(request):
    return _aliases_page(request)


@admin_required
@require_POST
def aliases_delete(request):
    ids = _selected_ids(request)
    kept = _synced(ids).count()
    deleted = Capcode.objects.filter(pk__in=ids).exclude(
        pk__in=_synced(ids)).delete()[1].get('paging.Capcode', 0)
    if deleted:
        alias_source.aliases_changed()
    if kept:
        messages.warning(request, '%d not deleted: %s' % (kept, SYNCED_TEXT))
    if deleted or not kept:
        messages.success(request, 'Deleted %d aliases' % deleted)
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
            form.write(capcode)
        changed = True
        result = 'updated' if instance else 'created'
        if capcode.from_source:
            result = 'updated (filter and plugins only: from the source)'
        results.append((address, capcode.alias, result))
    if changed:
        alias_source.aliases_changed()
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
                   synced=instance is not None and
                   _synced([instance.pk]).exists(),
                   existing=getattr(form, 'existing_alias', None),
                   templates=settings_store.get('aliases.templates'))


@admin_required
@require_POST
def alias_delete(request, alias_id):
    capcode = get_object_or_404(Capcode, pk=alias_id)
    if _synced([capcode.pk]).exists():
        messages.error(request, 'Not deleted: ' + SYNCED_TEXT)
        return redirect('/admin/aliases/%d' % capcode.pk)
    capcode.delete()
    alias_source.aliases_changed()
    messages.success(request, 'Alias deleted')
    return redirect('/admin/aliases')


# -- alias source (D28) -------------------------------------------------------

def _when(seconds):
    """Unix seconds -> datetime for the template, or None for never."""
    return datetime.datetime.fromtimestamp(
        seconds, datetime.timezone.utc) if seconds else None


@admin_required
@require_http_methods(['GET', 'HEAD', 'POST'])
def alias_source_page(request):
    source = alias_source.get_source()
    form = admin_forms.AliasSourceForm(request.POST or None, instance=source)
    if request.method == 'POST':
        if form.is_valid():
            saved = form.save()
            log.info('Alias source set to %s by %s', saved.url,
                     request.user.username)
            messages.success(request, 'Alias source saved!')
            return redirect('/admin/aliases/source')
        messages.error(request, 'Error saving the alias source')
        source = alias_source.get_source()  # Not the posted values.
    mine = Capcode.objects.filter(from_source=True)
    events = [{'time': _when(e.time), 'address': e.address,
               'action': e.action, 'detail': e.detail}
              for e in AliasSyncEvent.objects.order_by('-id')[
                  :SYNC_EVENTS_SHOWN]]
    return _render(
        request, 'web/admin/alias_source.html', 'Admin', form=form,
        source=source,
        last_check=_when(source.last_check) if source else None,
        last_success=_when(source.last_success) if source else None,
        synced=mine.filter(source_data__isnull=False).count(),
        removed=mine.filter(source_data__isnull=True).count(),
        kept=Capcode.objects.filter(from_source=False,
                                    source_data__isnull=False).count(),
        events=events)


@admin_required
@require_POST
def alias_source_sync(request):
    try:
        counts = alias_source.run(force=True)
    except alias_source.SyncError as err:
        messages.error(request, 'Sync failed: %s' % err)
    else:
        if counts is None:
            messages.warning(request, 'No sync: the source is off, or '
                                      'another sync started.')
        else:
            messages.success(request, 'Sync done: %s'
                             % alias_source.summary(counts))
    return redirect('/admin/aliases/source')


@admin_required
@require_POST
def alias_source_remove(request):
    alias_source.remove_source()
    log.info('Alias source removed by %s', request.user.username)
    messages.success(request, 'Alias source removed. All aliases stay, as '
                              'local aliases.')
    return redirect('/admin/aliases/source')


@admin_required
@require_POST
def aliases_use_source(request):
    changed = alias_source.use_source(_selected_ids(request))
    messages.success(request, '%d aliases now come from the source'
                     % changed)
    return redirect('/admin/aliases')


@admin_required
@require_POST
def alias_owner(request, alias_id):
    """Change who controls one alias: the source or this server."""
    capcode = get_object_or_404(Capcode, pk=alias_id)
    if request.POST.get('owner') == 'source':
        done = alias_source.use_source([capcode.pk])
        text = 'This alias now comes from the source'
    else:
        done = alias_source.make_local([capcode.pk])
        text = 'This alias is now local'
    if done:
        messages.success(request, text)
    return redirect('/admin/aliases/%d' % capcode.pk)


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

def _plugin_row(plugin, key, conf, token=None):
    """One plugin card on the settings page. token: the field name part
    of a new (unsaved) copy; default: from the key."""
    token = token or settings_forms.field_token(key)
    is_copy = key != plugin.name

    def field(item):
        return 'plugin__%s__%s' % (token, item)
    items = []
    for item in plugin.config:
        value = conf.get(item['name'])
        if item.get('type') == 'select' and isinstance(value, dict):
            value = value.get('value')
        items.append({
            'item': item,
            'name': field(item['name']),
            'value': '' if item.get('type') == 'password' else value,
            'has_value': bool(value),
        })
    is_new = token != settings_forms.field_token(key)
    if is_new:
        title = '%s (new copy)' % plugin.name
    else:
        title = runner.copy_title(key, conf) if is_copy else plugin.name
    return {'plugin': plugin, 'key': key, 'token': token, 'title': title,
            'is_copy': is_copy, 'is_new': is_new,
            'can_copy': not is_copy and plugin.name in runner.AFTER_NAMES,
            'label': conf.get(runner.COPY_LABEL) or '',
            'label_name': field('label'), 'present_name': field('present'),
            'delete_name': field('delete'),
            'enabled': bool(conf.get('enable')),
            'enable_name': field('enable'),
            'items': items}


def _settings_page(request, form, new_key=None, errors=()):
    values = settings_store.get_all()
    plugin_rows = []
    copy_templates = []
    confs = values['plugins']
    copies = {}
    for plugin, key, conf in runner.after_instances(confs):
        if key != plugin.name:
            copies.setdefault(plugin.name, []).append((key, conf))
    for plugin in runner.BEFORE + runner.AFTER:
        conf = confs.get(plugin.name) if isinstance(
            confs.get(plugin.name), dict) else {}
        plugin_rows.append(_plugin_row(plugin, plugin.name, conf))
        for key, copy_conf in copies.get(plugin.name, ()):
            plugin_rows.append(_plugin_row(plugin, key, copy_conf))
        if plugin.name in runner.AFTER_NAMES:
            # '+' clones this; admin.js replaces __N__ with a number.
            copy_templates.append(_plugin_row(
                plugin, runner.copy_key(plugin.name, 2), {},
                token='%s-new__N__' % plugin.name))
    modes = {True: 'highlight', 'true': 'highlight', 'replace': 'replace'}
    replace_rows = [dict(r, mode=modes.get(r.get('highlight'), ''))
                    for r in values['messages.replaceText']
                    if isinstance(r, dict)]
    return _render(request, 'web/admin/settings.html', 'Admin', form=form,
                   replace_rows=replace_rows,
                   templates=values['aliases.templates'],
                   plugin_rows=plugin_rows, copy_templates=copy_templates,
                   keys=ApiKey.objects.order_by(
                       'name', 'id'), new_key=new_key, errors=errors)


def _drop_alias_plugin_conf(keys):
    """Remove the per-alias settings of deleted plugin copies. Returns
    the number of aliases changed. Call in the settings transaction."""
    changed = 0
    if not keys:
        return changed
    for capcode in Capcode.objects.only('id', 'pluginconf').iterator():
        conf = capcode.pluginconf
        if not isinstance(conf, dict) or not any(k in conf for k in keys):
            continue
        for key in keys:
            conf.pop(key, None)
        Capcode.objects.filter(pk=capcode.pk).update(pluginconf=conf)
        changed += 1
    return changed


@admin_required
@require_http_methods(['GET', 'HEAD', 'POST'])
def settings_page(request):
    if request.method != 'POST':
        return _settings_page(request, settings_forms.SettingsForm())
    form = settings_forms.SettingsForm(request.POST)
    replace_text, rt_errors = settings_forms.parse_replace_text(request.POST)
    templates, tpl_errors = settings_forms.parse_templates(request.POST)
    plugins, next_copy, deleted, plugin_errors = \
        settings_forms.parse_plugins(request.POST,
                                     settings_store.get('plugins'),
                                     settings_store.get('plugins.nextCopy'))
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
        settings_store.set_value('plugins.nextCopy', next_copy)
        cleaned = _drop_alias_plugin_conf(deleted)
    for key in deleted:
        log.info('Plugin copy %s deleted by %s', key, request.user.username)
    if deleted:
        messages.info(request, 'Deleted %s; removed %s from %d %s.' % (
            ', '.join(deleted), 'its settings' if len(deleted) == 1
            else 'their settings', cleaned,
            'alias' if cleaned == 1 else 'aliases'))
    messages.success(request, 'Settings saved!')
    return redirect('/admin/settings')


@admin_required
@require_POST
def api_key_new(request):
    name = request.POST.get('name', '').strip()[:100]
    scope = request.POST.get('scope')
    if not name or scope not in dict(ApiKey.SCOPE_CHOICES):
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
