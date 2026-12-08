from django.core.management.base import BaseCommand
from django.db import transaction

from paging import search


class Command(BaseCommand):
    help = 'Rebuild the full-text search index from messages and capcodes.'

    def handle(self, *args, **options):
        with transaction.atomic():
            search.rebuild()
        self.stdout.write(self.style.SUCCESS('Search index rebuilt.'))
