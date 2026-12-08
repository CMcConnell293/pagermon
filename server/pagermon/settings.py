"""Django settings for the PagerMon server.

All runtime state lives in one data directory (PAGERMON_DATA_DIR,
default ./data). In Docker this is the /data volume. It holds the SQLite
database, the generated secret key and the Shell plugin scripts.

Environment variables:
    PAGERMON_DATA_DIR       Data directory (default: ./data).
    PAGERMON_SECRET_KEY     Secret key. If unset, a key is generated once
                            into DATA_DIR/secret_key (mode 0600).
    PAGERMON_ALLOWED_HOSTS  Comma-separated host names (default: *).
    PAGERMON_DEBUG          "1" for debug mode. Never in production.
    PAGERMON_LOG_LEVEL      DEBUG, INFO, WARNING or ERROR (default INFO).
    PAGERMON_HTTPS          "1" behind a TLS reverse proxy (secure cookies).
    PAGERMON_CSRF_TRUSTED_ORIGINS  Comma-separated origins for HTTPS.
    PAGERMON_POLL_SECONDS   Messages page polling interval (default 5).
"""

import datetime
import os
import secrets
import sys
import tempfile
import zoneinfo
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get('PAGERMON_DATA_DIR',
                               BASE_DIR / 'data')).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
try:
    # The data dir holds the DB (with plugin secrets) and the secret key.
    DATA_DIR.chmod(0o700)
except OSError:
    pass  # Not the owner (e.g. a mounted volume); the operator decides.


def _load_secret_key():
    """Return the secret key from the environment or the data directory.

    Several worker processes can start at the same time. Each writes a
    complete key to its own temp file, then os.link() publishes it. The
    link fails if the file exists, so only one key wins, and no process
    can read a half-written file.
    """
    key = os.environ.get('PAGERMON_SECRET_KEY')
    if key:
        return key
    path = DATA_DIR / 'secret_key'
    if not path.exists():
        fd, tmp = tempfile.mkstemp(dir=DATA_DIR, prefix='.secret_key.')
        try:
            with os.fdopen(fd, 'w', encoding='ascii') as handle:
                handle.write(secrets.token_urlsafe(50))
            os.chmod(tmp, 0o600)
            os.link(tmp, path)
        except FileExistsError:
            pass
        finally:
            os.remove(tmp)
    key = path.read_text(encoding='ascii').strip()
    if not key:
        raise RuntimeError('%s is empty; delete it to make a new key' % path)
    return key


SECRET_KEY = _load_secret_key()
DEBUG = os.environ.get('PAGERMON_DEBUG') == '1'
ALLOWED_HOSTS = [h.strip() for h in
                 os.environ.get('PAGERMON_ALLOWED_HOSTS', '*').split(',')
                 if h.strip()]

INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'axes',
    'accounts',
    'paging',
    'web',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'web.middleware.ContentSecurityPolicyMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # Last, as the django-axes documentation says.
    'axes.middleware.AxesMiddleware',
]

ROOT_URLCONF = 'pagermon.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'pagermon.wsgi.application'

# SQLite tuning (docs/ARCHITECTURE.md section 4):
# - WAL lets readers work while one writer writes.
# - busy_timeout waits for a lock instead of failing at once.
# - IMMEDIATE takes the write lock at BEGIN, so a read-then-write
#   transaction (duplicate check + insert) cannot deadlock or race.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': DATA_DIR / 'pagermon.db',
        'OPTIONS': {
            'init_command': ('PRAGMA journal_mode=WAL;'
                             'PRAGMA synchronous=NORMAL;'
                             'PRAGMA foreign_keys=ON;'),
            'timeout': 20,
            'transaction_mode': 'IMMEDIATE',
        },
    }
}

AUTH_USER_MODEL = 'accounts.User'
AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesStandaloneBackend',
    'django.contrib.auth.backends.ModelBackend',
]
LOGIN_URL = '/auth/login'
# Flash messages in the session, not in a cookie.
MESSAGE_STORAGE = 'django.contrib.messages.storage.session.SessionStorage'

# Login throttle (D8). Legacy: 5 free tries, then up to 15 minutes.
# The lock is per username + IP address, so an attacker cannot lock a
# user out from every address, and users behind one proxy address do
# not lock each other out.
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = datetime.timedelta(minutes=15)
AXES_LOCKOUT_PARAMETERS = [['username', 'ip_address']]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_CALLABLE = 'accounts.views.lockout'
AXES_DISABLE_ACCESS_LOG = True  # Store failed attempts only.
AXES_VERBOSE = False

# PBKDF2 for new hashes. LegacyBCrypt only verifies imported legacy hashes;
# Django rehashes them to PBKDF2 at the next successful login.
PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
    'accounts.hashers.LegacyBCryptPasswordHasher',
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.'
             'UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.'
             'MinimumLengthValidator',
     'OPTIONS': {'min_length': 10}},
    {'NAME': 'django.contrib.auth.password_validation.'
             'CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.'
             'NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'


def _time_zone():
    """IANA name from the TZ environment variable (Docker), else UTC.

    Django sets the process time zone to TIME_ZONE, so this also sets the
    time in the logs. Stored times stay UTC. The Messages page shows times
    in the browser's time zone.
    """
    name = (os.environ.get('TZ') or '').lstrip(':')
    if not name:
        return 'UTC'
    try:
        zoneinfo.ZoneInfo(name)
    except (ValueError, zoneinfo.ZoneInfoNotFoundError):
        print('PagerMon: TZ=%r is not an IANA time zone name; using UTC.'
              % name, file=sys.stderr)
        return 'UTC'
    return name


TIME_ZONE = _time_zone()
USE_I18N = False
USE_TZ = True

STATIC_URL = 'static/'
_STATIC_MANIFEST = os.environ.get('PAGERMON_STATIC_MANIFEST') == '1'
STATIC_ROOT = BASE_DIR / 'staticfiles'
if not _STATIC_MANIFEST and not STATIC_ROOT.exists():
    STATIC_ROOT = None  # No collectstatic yet: serve from the app dirs.
# Hashed file names + long cache headers after `collectstatic`. Tests
# and runserver use the plain finders.
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'
        if _STATIC_MANIFEST else
        'django.contrib.staticfiles.storage.StaticFilesStorage',
    },
}
# Without collectstatic (development, tests), serve from the app dirs.
WHITENOISE_USE_FINDERS = True

# How often the Messages page asks for new messages (seconds).
PAGERMON_POLL_SECONDS = int(os.environ.get('PAGERMON_POLL_SECONDS', '5'))
PAGERMON_VERSION = '1.0.0-dev'

DEFAULT_AUTO_FIELD = 'django.db.models.AutoField'

# Cookies and headers. The server is HTTP on a LAN by default, so the
# Secure flag is off unless PAGERMON_HTTPS=1 (behind a TLS proxy).
_HTTPS = os.environ.get('PAGERMON_HTTPS') == '1'
SESSION_COOKIE_SECURE = _HTTPS
CSRF_COOKIE_SECURE = _HTTPS
if _HTTPS:
    # Behind a TLS reverse proxy that sets X-Forwarded-Proto.
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
# e.g. https://pager.example.org (needed for HTTPS behind a proxy).
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get(
    'PAGERMON_CSRF_TRUSTED_ORIGINS', '').split(',') if o.strip()]
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_AGE = 7 * 24 * 60 * 60  # 1 week, as legacy.
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'
DATA_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024  # 1 MB, as legacy body limit.

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'plain': {'format': '%(asctime)s %(levelname)s %(name)s %(message)s'},
    },
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'formatter': 'plain'},
    },
    'root': {
        'handlers': ['console'],
        'level': os.environ.get('PAGERMON_LOG_LEVEL', 'INFO'),
    },
}
