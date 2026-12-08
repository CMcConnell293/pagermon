"""Who is calling the API, and what may they do.

Legacy rules (legacy/server/middleware/authhelper.js), kept here:
- Ingest and admin API: an admin session or an API key.
- Message reads: open, unless the setting messages.apiSecurity is on;
  then a session (any role) or an API key.
- An API key is not an admin for the PDW "adminShow" view, and it sees
  full rows in HideCapcode mode.

Changes from legacy:
- API keys have a scope. An 'ingest' key may only POST messages.
- A session POST must pass the CSRF check. An API key request does not
  use cookies, so it has no CSRF check.
- A valid API key is used even when apiSecurity is off (legacy ignored
  the key then). An invalid key is still ignored when apiSecurity is
  off, as legacy did.
"""

from django.http import JsonResponse
from django.middleware.csrf import CsrfViewMiddleware

from accounts.models import ApiKey, User

ANON = 'anon'
USER = 'user'
ADMIN = 'admin'
KEY_INGEST = 'key_ingest'
KEY_ADMIN = 'key_admin'

# Legacy passport error body; clients may read it.
UNAUTHORIZED_BODY = {'error': {'name': 'AuthenticationError',
                               'message': 'Unauthorized',
                               'text': 'AuthenticationError: Unauthorized'}}


class Viewer(object):

    def __init__(self, kind, user=None, key=None):
        self.kind = kind
        self.user = user
        self.key = key

    @property
    def is_session(self):
        return self.kind in (USER, ADMIN)

    @property
    def sees_hidden_fields(self):
        """HideCapcode mode hides address from anon and plain users."""
        return self.kind not in (ANON, USER)

    @property
    def is_pdw_admin(self):
        """Only an admin session gets the PDW adminShow view."""
        return self.kind == ADMIN

    @property
    def may_read_secure(self):
        return self.kind in (USER, ADMIN, KEY_ADMIN)

    @property
    def may_ingest(self):
        return self.kind in (ADMIN, KEY_INGEST, KEY_ADMIN)

    @property
    def may_admin(self):
        return self.kind in (ADMIN, KEY_ADMIN)


def get_viewer(request):
    """Return the Viewer for a request.

    The `apikey` header wins over a session cookie, so a request with a
    key never depends on cookies (and never needs a CSRF token).
    """
    raw_key = request.headers.get('apikey')
    if raw_key:
        key = ApiKey.objects.authenticate(raw_key)
        if key is not None:
            kind = KEY_ADMIN if key.scope == ApiKey.SCOPE_ADMIN \
                else KEY_INGEST
            return Viewer(kind, key=key)
        return Viewer(ANON)
    user = request.user
    if user.is_authenticated and user.is_active:
        kind = ADMIN if user.role == User.ROLE_ADMIN else USER
        return Viewer(kind, user=user)
    return Viewer(ANON)


def unauthorized():
    return JsonResponse(UNAUTHORIZED_BODY, status=401)


def csrf_failure(request, viewer):
    """Return a 403 response if a session request fails CSRF, else None."""
    if not viewer.is_session or request.method in ('GET', 'HEAD',
                                                   'OPTIONS', 'TRACE'):
        return None
    check = CsrfViewMiddleware(lambda req: None)
    check.process_request(request)
    reason = check.process_view(request, None, (), {})
    if reason is not None:
        return JsonResponse({'error': 'CSRF check failed'}, status=403)
    return None
