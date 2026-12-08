"""Create the first admin user if there is no active admin (D: first run).

Owner decision 2026-12-08: (a) user 'admin' with a random password that
is printed one time; (b) optional: PAGERMON_ADMIN_USER and
PAGERMON_ADMIN_PASSWORD from the environment.
"""

import os
import secrets

from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import User


class Command(BaseCommand):
    help = 'Create the first admin user if no active admin exists.'

    def handle(self, *args, **options):
        with transaction.atomic():
            if User.objects.filter(role=User.ROLE_ADMIN,
                                   is_active=True).exists():
                return
            username = os.environ.get('PAGERMON_ADMIN_USER') or 'admin'
            password = os.environ.get('PAGERMON_ADMIN_PASSWORD')
            from_env = bool(password)
            if User.objects.filter(username=username).exists():
                raise CommandError(
                    'No active admin, and the user "%s" exists. Make it an '
                    'active admin with manage.py shell, or set '
                    'PAGERMON_ADMIN_USER to a new name.' % username)
            user = User(username=username, role=User.ROLE_ADMIN,
                        first_name='Admin',
                        email='%s@localhost.invalid' % username)
            if from_env:
                try:
                    password_validation.validate_password(password, user)
                except ValidationError as err:
                    raise CommandError('PAGERMON_ADMIN_PASSWORD: %s'
                                       % ' '.join(err.messages))
            else:
                password = secrets.token_urlsafe(15)
            user.set_password(password)
            user.save()
        if from_env:
            self.stdout.write('Created admin user "%s" (password from '
                              'PAGERMON_ADMIN_PASSWORD).' % username)
            return
        line = '=' * 64
        self.stdout.write('\n'.join([
            line,
            'PagerMon: created the first admin user.',
            '  username: %s' % username,
            '  password: %s' % password,
            'This password is shown only once. Sign in and change it',
            '(menu: your name > Reset Password).',
            line]))
