"""manage.py ensure_admin (container first start)."""

import io
import os
import re
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from accounts.models import User

ENV_KEYS = ('PAGERMON_ADMIN_USER', 'PAGERMON_ADMIN_PASSWORD')


def run(**env):
    clean = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
    clean.update(env)
    out = io.StringIO()
    with mock.patch.dict(os.environ, clean, clear=True):
        call_command('ensure_admin', stdout=out)
    return out.getvalue()


class EnsureAdminTests(TestCase):

    def test_random_password_printed_once(self):
        out = run()
        match = re.search(r'password: (\S+)', out)
        self.assertIsNotNone(match)
        user = User.objects.get(username='admin')
        self.assertEqual(user.role, User.ROLE_ADMIN)
        self.assertTrue(user.check_password(match.group(1)))
        self.assertGreaterEqual(len(match.group(1)), 20)
        # Second start: nothing made, nothing printed.
        self.assertEqual(run(), '')
        self.assertEqual(User.objects.count(), 1)

    def test_password_from_env_is_not_printed(self):
        pw = 'a-Long-env-password-1234'
        out = run(PAGERMON_ADMIN_USER='boss', PAGERMON_ADMIN_PASSWORD=pw)
        self.assertNotIn(pw, out)
        user = User.objects.get(username='boss')
        self.assertTrue(user.check_password(pw))
        self.assertEqual(user.role, User.ROLE_ADMIN)

    def test_weak_env_password_refused(self):
        with self.assertRaises(CommandError):
            run(PAGERMON_ADMIN_PASSWORD='123')
        self.assertFalse(User.objects.exists())

    def test_existing_active_admin_is_kept(self):
        User.objects.create_user(username='old', email='o@x.invalid',
                                 password='x' * 20, role=User.ROLE_ADMIN)
        self.assertEqual(run(), '')
        self.assertEqual(User.objects.count(), 1)

    def test_disabled_admin_does_not_count(self):
        User.objects.create_user(username='old', email='o@x.invalid',
                                 password='x' * 20, role=User.ROLE_ADMIN,
                                 is_active=False)
        self.assertIn('password:', run())
        self.assertTrue(User.objects.filter(username='admin').exists())

    def test_name_taken_by_non_admin_stops(self):
        User.objects.create_user(username='admin', email='a@x.invalid',
                                 password='x' * 20, role=User.ROLE_USER)
        with self.assertRaises(CommandError):
            run()
        user = User.objects.get(username='admin')
        self.assertEqual(user.role, User.ROLE_USER)  # never promoted
