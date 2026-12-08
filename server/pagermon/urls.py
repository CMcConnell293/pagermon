"""URL configuration. Routes are added phase by phase (ARCHITECTURE.md §9).

Legacy Express routes matched with or without a trailing slash, so the
API patterns accept both.
"""

from django.templatetags.static import static
from django.urls import re_path
from django.views.generic.base import RedirectView

from accounts import views as account_views
from paging import api_views
from web import views as web_views

urlpatterns = [
    re_path(r'^(?:api|post)/messages/?$', api_views.messages),
    re_path(r'^api/messages/(?P<message_id>[^/]+)/?$',
            api_views.message_detail),
    re_path(r'^api/messageSearch/?$', api_views.message_search),
    re_path(r'^api/capcodes/?$', api_views.capcodes),
    re_path(r'^api/capcodeRefresh/?$', api_views.capcode_refresh),
    re_path(r'^api/capcodeExport/?$', api_views.capcode_export),
    # Account pages (legacy /auth/...).
    re_path(r'^auth/login/?$', account_views.login_view),
    re_path(r'^auth/logout/?$', account_views.logout_view),
    re_path(r'^auth/profile/?$', account_views.profile_view),
    re_path(r'^auth/reset/?$', account_views.password_view),
    re_path(r'^auth/register/?$', account_views.register_view),
    # Pages.
    re_path(r'^$', web_views.messages, name='messages'),
    re_path(r'^(?P<page>\d+)/?$', web_views.messages),
    re_path(r'^favicon\.ico$', RedirectView.as_view(
        url=static('web/icons/favicon.ico'), permanent=False)),
]
