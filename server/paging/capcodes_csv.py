"""Capcode (alias) list order and CSV export/import (contract C4)."""

import csv
import io
import json

from django.db.models import Value
from django.db.models.functions import Replace

from paging.models import Capcode

CSV_COLUMNS = ('id', 'address', 'alias', 'agency', 'icon', 'color',
               'pluginconf', 'ignore')
MAX_IMPORT_ROWS = 10000


def sorted_capcodes():
    """Legacy order: REPLACE(address, '_', '%') ascending."""
    return Capcode.objects.annotate(
        specificity=Replace('address', Value('_'), Value('%')),
    ).order_by('specificity', 'id')


def as_dict(capcode):
    """Legacy JSON shape. pluginconf is JSON text, as legacy stored it."""
    return {
        'id': capcode.id, 'address': capcode.address,
        'alias': capcode.alias, 'agency': capcode.agency,
        'icon': capcode.icon, 'color': capcode.color,
        'pluginconf': json.dumps(capcode.pluginconf),
        'ignore': int(capcode.ignore),
    }


def export_csv():
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(CSV_COLUMNS)
    for capcode in sorted_capcodes():
        row = as_dict(capcode)
        # Legacy (json-2-csv) wrote None as the text 'null'.
        writer.writerow(['null' if row[col] is None else row[col]
                         for col in CSV_COLUMNS])
    return out.getvalue().rstrip('\n')


class CsvImportError(ValueError):
    pass


def read_import(text):
    """Parse an import CSV. Return a list of row dicts.

    Required columns: address, alias. Optional: agency, color, icon,
    ignore, pluginconf (legacy import modal). Other columns (id) are
    not used: rows match existing aliases by address.
    """
    reader = csv.DictReader(io.StringIO(text))
    header = [h.strip() for h in (reader.fieldnames or [])]
    if 'address' not in header or 'alias' not in header:
        raise CsvImportError('The CSV must have "address" and "alias" columns')
    reader.fieldnames = header
    rows = []
    for row in reader:
        if len(rows) >= MAX_IMPORT_ROWS:
            raise CsvImportError('More than %d rows' % MAX_IMPORT_ROWS)
        rows.append({k: (v or '').strip() for k, v in row.items()
                     if k is not None})
    return rows
