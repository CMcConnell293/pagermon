"""User accounts and API keys."""

import datetime
import hashlib
import hmac
import secrets

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

KEY_PREFIX_LEN = 8
LAST_USED_STEP = datetime.timedelta(minutes=1)


class User(AbstractUser):
    """A PagerMon user.

    Legacy mapping: givenname -> first_name, surname -> last_name,
    status 'active'/'disabled' -> is_active, role -> role.
    """

    ROLE_ADMIN = 'admin'
    ROLE_USER = 'user'
    ROLE_CHOICES = [(ROLE_ADMIN, 'Admin'), (ROLE_USER, 'User')]

    # Legacy columns were 255 characters; Django's default is 150.
    first_name = models.CharField(max_length=255, blank=True)
    last_name = models.CharField(max_length=255, blank=True)
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=10, choices=ROLE_CHOICES,
                            default=ROLE_USER)

    @property
    def is_pagermon_admin(self):
        return self.is_active and self.role == self.ROLE_ADMIN


def hash_key(raw_key):
    """Return the SHA-256 hex digest of an API key.

    Generated keys have 256 bits of entropy, so a fast hash is enough.
    """
    return hashlib.sha256(raw_key.encode('utf-8')).hexdigest()


class ApiKeyManager(models.Manager):

    def create_key(self, name, scope):
        """Create a key. Return (ApiKey, raw_key). Show raw_key once only."""
        raw_key = 'pm_' + secrets.token_urlsafe(32)
        return self.add_existing_key(name, scope, raw_key), raw_key

    def add_existing_key(self, name, scope, raw_key):
        """Store a key that already exists (legacy import, tests)."""
        return self.create(name=name, scope=scope,
                           prefix=raw_key[:KEY_PREFIX_LEN],
                           key_hash=hash_key(raw_key))

    def authenticate(self, raw_key):
        """Return the matching ApiKey or None. Constant-time compare."""
        if not raw_key:
            return None
        digest = hash_key(raw_key)
        found = None
        for key in self.filter(prefix=raw_key[:KEY_PREFIX_LEN]):
            if hmac.compare_digest(key.key_hash, digest):
                found = key
        now = timezone.now()
        if found is not None and (found.last_used is None or
                                  now - found.last_used > LAST_USED_STEP):
            # At most one write per key per minute: each write takes the
            # SQLite write lock. update() so no other field is overwritten.
            self.filter(pk=found.pk).update(last_used=now)
        return found


class ApiKey(models.Model):
    """An API key. Only a hash of the key is stored."""

    SCOPE_INGEST = 'ingest'
    SCOPE_ALIASES = 'aliases'
    SCOPE_ADMIN = 'admin'
    SCOPE_CHOICES = [(SCOPE_INGEST, 'Ingest messages only'),
                     (SCOPE_ALIASES, 'Read the alias feed only'),
                     (SCOPE_ADMIN, 'Full admin API')]

    name = models.CharField(max_length=100)
    scope = models.CharField(max_length=10, choices=SCOPE_CHOICES)
    prefix = models.CharField(max_length=KEY_PREFIX_LEN, db_index=True)
    key_hash = models.CharField(max_length=64, unique=True)
    created = models.DateTimeField(default=timezone.now)
    last_used = models.DateTimeField(null=True, blank=True)

    objects = ApiKeyManager()

    def __str__(self):
        return '%s (%s, %s...)' % (self.name, self.scope, self.prefix)
