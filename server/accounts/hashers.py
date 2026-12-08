"""Password hasher for imported legacy (bcryptjs) hashes."""

from django.contrib.auth.hashers import BCryptPasswordHasher
from django.utils.encoding import force_bytes

BCRYPT_MAX_BYTES = 72


class LegacyBCryptPasswordHasher(BCryptPasswordHasher):
    """Verify legacy `bcrypt$$2a$...` hashes.

    bcryptjs (legacy) silently used only the first 72 bytes of the
    UTF-8 password. The `bcrypt` package (5.x) raises ValueError for
    longer input, so a long password at login caused a server error.
    This class truncates as bcryptjs did, so both cases work:
    long legacy passwords still verify, and long wrong passwords fail.

    Only used to verify. New hashes are PBKDF2 (first in
    PASSWORD_HASHERS), and Django rehashes at the next login.
    """

    def encode(self, password, salt):
        # Same as the parent (digest is None for this algorithm), but
        # the bytes are truncated. Truncation can cut a multi-byte UTF-8
        # character; bcryptjs did the same, so the result still matches.
        bcrypt = self._load_library()
        password = force_bytes(password)[:BCRYPT_MAX_BYTES]
        data = bcrypt.hashpw(password, salt)
        return '%s$%s' % (self.algorithm, data.decode('ascii'))
