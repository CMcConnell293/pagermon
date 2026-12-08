from django.core.management.base import BaseCommand, CommandError

from paging.legacy_import import LegacyImportError, run_import


class Command(BaseCommand):
    help = ('Import a legacy PagerMon SQLite database (and optionally its '
            'config.json) into an empty database. The legacy files are '
            'opened read-only.')

    def add_arguments(self, parser):
        parser.add_argument('--db', required=True,
                            help='Legacy messages.db')
        parser.add_argument('--config',
                            help='Legacy config/config.json (settings, '
                                 'API keys, plugin settings)')

    def handle(self, *args, **options):
        try:
            report = run_import(options['db'], options.get('config'))
        except LegacyImportError as err:
            raise CommandError(str(err))
        for name in sorted(report.counts):
            self.stdout.write('%-32s %d' % (name, report.counts[name]))
        for text in report.warnings:
            self.stdout.write(self.style.WARNING('WARNING: ' + text))
        self.stdout.write(self.style.SUCCESS('Import complete.'))
