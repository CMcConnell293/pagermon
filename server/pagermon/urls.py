"""URL configuration. Routes are added phase by phase (ARCHITECTURE.md §9).

Legacy Express routes matched with or without a trailing slash, so the
API patterns accept both.
"""

from django.urls import re_path

from accounts import views as account_views
from paging import api_views
from web import admin_views
from web import views as web_views

urlpatterns = [
    re_path(r'^(?:api|post)/messages/?$', api_views.messages),
    re_path(r'^api/messages/(?P<message_id>[^/]+)/?$',
            api_views.message_detail),
    re_path(r'^api/messageSearch/?$', api_views.message_search),
    re_path(r'^api/capcodes/?$', api_views.capcodes),
    re_path(r'^api/aliasFeed/?$', api_views.alias_feed),
    re_path(r'^api/capcodeRefresh/?$', api_views.capcode_refresh),
    re_path(r'^api/capcodeExport/?$', api_views.capcode_export),
    # Account pages (legacy /auth/...).
    re_path(r'^auth/login/?$', account_views.login_view),
    re_path(r'^auth/logout/?$', account_views.logout_view),
    re_path(r'^auth/profile/?$', account_views.profile_view),
    re_path(r'^auth/reset/?$', account_views.password_view),
    re_path(r'^auth/register/?$', account_views.register_view),
    # Admin pages.
    re_path(r'^admin/?$', admin_views.admin_home),
    re_path(r'^admin/aliases/?$', admin_views.aliases),
    re_path(r'^admin/aliases/delete$', admin_views.aliases_delete),
    re_path(r'^admin/aliases/refresh$', admin_views.aliases_refresh),
    re_path(r'^admin/aliases/export$', admin_views.aliases_export),
    re_path(r'^admin/aliases/import$', admin_views.aliases_import),
    re_path(r'^admin/aliases/source/?$', admin_views.alias_source_page),
    re_path(r'^admin/aliases/source/sync$', admin_views.alias_source_sync),
    re_path(r'^admin/aliases/source/remove$',
            admin_views.alias_source_remove),
    re_path(r'^admin/aliases/use-source$', admin_views.aliases_use_source),
    re_path(r'^admin/aliases/(?P<alias_id>\d+)/owner$',
            admin_views.alias_owner),
    re_path(r'^admin/aliases/new/?$', admin_views.alias_detail),
    re_path(r'^admin/aliases/(?P<alias_id>\d+)/?$',
            admin_views.alias_detail),
    re_path(r'^admin/aliases/(?P<alias_id>\d+)/delete$',
            admin_views.alias_delete),
    re_path(r'^admin/users/?$', admin_views.users),
    re_path(r'^admin/users/delete$', admin_views.users_delete),
    re_path(r'^admin/users/new/?$', admin_views.user_detail),
    re_path(r'^admin/users/(?P<user_id>\d+)/?$', admin_views.user_detail),
    re_path(r'^admin/users/(?P<user_id>\d+)/delete$',
            admin_views.user_delete),
    re_path(r'^admin/users/(?P<user_id>\d+)/password$',
            admin_views.user_password),
    re_path(r'^admin/settings/?$', admin_views.settings_page),
    re_path(r'^admin/settings/keys/new$', admin_views.api_key_new),
    re_path(r'^admin/settings/keys/(?P<key_id>\d+)/delete$',
            admin_views.api_key_delete),
    re_path(r'^admin/settings/preview$', admin_views.popup_preview),
    re_path(r'^healthz$', web_views.healthz),
    # Pages.
    re_path(r'^$', web_views.messages, name='messages'),
    re_path(r'^(?P<page>\d+)/?$', web_views.messages),
    re_path(r'^favicon\.ico$', web_views.favicon),
]
