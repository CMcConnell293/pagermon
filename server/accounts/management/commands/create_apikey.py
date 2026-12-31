import sys

from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from accounts.models import ApiKey

MIN_KEY_LENGTH = 32


class Command(BaseCommand):
    help = ('Create an API key and print it once. Only a hash is stored, '
            'so the key cannot be shown again.')

    def add_arguments(self, parser):
        parser.add_argument('name', help='A name for the key, e.g. "reader"')
        scopes = [scope for scope, _label in ApiKey.SCOPE_CHOICES]
        parser.add_argument('--scope', choices=scopes,
                            default='ingest',
                            help='ingest: POST messages only (default); '
                                 'aliases: read the alias feed only; '
                                 'admin: full admin API')
        parser.add_argument('--stdin', action='store_true',
                            help='Read an existing key from stdin instead '
                                 'of generating one (keeps a key that '
                                 'decoders already use)')

    def handle(self, *args, **options):
        name = options['name'][:100]
        if options['stdin']:
            raw = sys.stdin.readline().strip()
            if len(raw) < MIN_KEY_LENGTH:
                raise CommandError('The key must be at least %d characters.'
                                   % MIN_KEY_LENGTH)
            try:
                ApiKey.objects.add_existing_key(name, options['scope'], raw)
            except IntegrityError:
                raise CommandError('This key is already stored.')
            self.stdout.write('Key stored.')
            return
        _key, raw = ApiKey.objects.create_key(name, options['scope'])
        self.stdout.write(raw)
