import bcrypt
from django.contrib.auth.hashers import check_password
from django.test import TestCase

from accounts.models import ApiKey, User, hash_key


class ApiKeyTests(TestCase):

    def test_create_and_authenticate(self):
        key, raw = ApiKey.objects.create_key('reader', ApiKey.SCOPE_INGEST)
        self.assertTrue(raw.startswith('pm_'))
        self.assertNotIn(raw, key.key_hash)
        self.assertEqual(ApiKey.objects.authenticate(raw), key)
        key.refresh_from_db()
        self.assertIsNotNone(key.last_used)

    def test_wrong_and_empty_keys(self):
        ApiKey.objects.create_key('reader', ApiKey.SCOPE_INGEST)
        self.assertIsNone(ApiKey.objects.authenticate('pm_wrong'))
        self.assertIsNone(ApiKey.objects.authenticate(''))
        self.assertIsNone(ApiKey.objects.authenticate(None))

    def test_same_prefix_different_key(self):
        a = ApiKey.objects.add_existing_key('a', 'admin', 'samepref-AAAA')
        b = ApiKey.objects.add_existing_key('b', 'admin', 'samepref-BBBB')
        self.assertEqual(ApiKey.objects.authenticate('samepref-BBBB'), b)
        self.assertEqual(ApiKey.objects.authenticate('samepref-AAAA'), a)
        self.assertIsNone(ApiKey.objects.authenticate('samepref-CCCC'))

    def test_only_hash_is_stored(self):
        key = ApiKey.objects.add_existing_key('a', 'admin', 'secret-value')
        self.assertEqual(key.key_hash, hash_key('secret-value'))


class LegacyPasswordTests(TestCase):
    """Legacy bcryptjs hashes ($2a$) must verify after import."""

    def legacy_user(self, password):
        legacy_hash = bcrypt.hashpw(password.encode(),
                                    bcrypt.gensalt(8, prefix=b'2a'))
        return User.objects.create(username='old', email='old@example.com',
                                   password='bcrypt$' + legacy_hash.decode())

    def test_legacy_hash_verifies_and_upgrades(self):
        user = self.legacy_user('correct horse battery')
        self.assertFalse(user.check_password('wrong'))
        self.assertTrue(user.check_password('correct horse battery'))
        user.refresh_from_db()
        self.assertTrue(user.password.startswith('pbkdf2_sha256$'))

    def test_real_bcryptjs_hashes(self):
        # Hashes made by bcryptjs (legacy library) with hashSync(p, 8).
        cases = [
            ('correct horse battery',
             '$2a$08$i/QSZEOaauLaXopoDnT1huV.yWUk1Zs6e3gMRfqXOoq9Nv8Jhdqhi'),
            # 80 bytes: bcryptjs used the first 72 only.
            ('Ä' * 30 + 'a' * 20,
             '$2a$08$HMbfXoIMhASAEZdnQUGhaem9vzs.lpbNiUyIQcyAEAmc4UsmwW4Iq'),
            # 74 bytes: byte 72 is inside the two-byte character.
            ('a' * 71 + 'Ä' + 'b',
             '$2a$08$nhS1iG4vbZl0oeOK0ZdDBu.6O/t9Ie144upE/zBMz3RU1uShcLCHO'),
        ]
        for password, legacy_hash in cases:
            encoded = 'bcrypt$' + legacy_hash
            self.assertTrue(check_password(password, encoded), password)
            self.assertFalse(check_password(password[:-25] + 'X', encoded))

    def test_long_password_does_not_crash(self):
        # bcrypt 5 raises ValueError for passwords over 72 bytes. A login
        # attempt with a long password must fail, not raise.
        user = self.legacy_user('short-password')
        self.assertFalse(check_password('x' * 100, user.password))
