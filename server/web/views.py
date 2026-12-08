"""HTML pages. The pages fetch their data from the JSON API."""

from django.conf import settings
from django.db import connection
from django.http import HttpResponse
from django.templatetags.static import static
from django.shortcuts import redirect, render
from django.views.decorators.http import require_safe

from paging import settings_store
from paging.api_auth import ADMIN, get_viewer
from web.sanitize import clean_html


def page_context(request, page_title):
    """Values the base template needs (legacy res.locals)."""
    values = settings_store.get_all()
    viewer = get_viewer(request)
    return {
        'monitor_name': values['global.monitorName'] or 'PagerMon',
        'page_title': page_title,
        'version': settings.PAGERMON_VERSION,
        'login': viewer.is_session,
        'is_admin': viewer.kind == ADMIN,
        'register': values['auth.registration'],
        'settings_values': values,
    }


@require_safe
def messages(request, page=None):
    """The Messages page (legacy views/index.ejs)."""
    context = page_context(request, 'Home')
    values = context['settings_values']
    if values['messages.apiSecurity'] and not context['login']:
        return redirect('/auth/login')
    admin = context['is_admin']
    context.update({
        'nav_active': 'home',
        'show_source': not values['messages.HideSource'] or admin,
        'show_capcode': not values['messages.HideCapcode'] or admin,
        'search_top': values['global.searchLocation'] == 'top',
        'front_popup': values['global.frontPopupEnable'],
        'front_popup_title': values['global.frontPopupTitle'],
        'front_popup_html': clean_html(values['global.frontPopupContent']),
        'page_config': {
            'loggedIn': context['login'],
            'isAdmin': admin,
            'showSource': not values['messages.HideSource'] or admin,
            'showCapcode': not values['messages.HideCapcode'] or admin,
            'smallIcons': values['messages.iconsize'] == 'small',
            'pollSeconds': settings.PAGERMON_POLL_SECONDS,
            'notifyIcon': static('web/icons/favicon-32x32.png'),
        },
    })
    return render(request, 'web/messages.html', context)


def healthz(request):
    """Container health check: the app answers and the database works."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT 1')
    return HttpResponse('ok', content_type='text/plain')


def favicon(request):
    """Browsers ask for /favicon.ico; the file has a hashed static name."""
    return redirect(static('web/icons/favicon.ico'))
