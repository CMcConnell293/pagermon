"""Full-text search index (SQLite FTS5).

`messages_search` holds one row per message (rowid = messages.id) with
the message text and the alias and agency of its capcode. Triggers keep
it up to date (created in migration 0002_search_fts5). Legacy copied
alias and agency into its FTS3 index at insert time only, so a capcode
rename left the index wrong; the capcodes UPDATE trigger fixes that.
"""

from django.db import connection

REBUILD_SQL = [
    'DELETE FROM messages_search',
    """INSERT INTO messages_search(rowid, message, alias, agency)
       SELECT m.id, m.message, c.alias, c.agency
       FROM messages m LEFT JOIN capcodes c ON c.id = m.alias_id""",
]


def rebuild():
    """Rebuild the whole index from the messages and capcodes tables."""
    with connection.cursor() as cursor:
        for sql in REBUILD_SQL:
            cursor.execute(sql)
