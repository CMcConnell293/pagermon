"""Create the FTS5 search index and its triggers (see paging/search.py).

The SQL is copied here, not imported, so this migration does not change
if paging/search.py changes later.
"""

from django.db import migrations

CREATE_SQL = [
    """CREATE VIRTUAL TABLE messages_search
       USING fts5(message, alias, agency)""",
    """CREATE TRIGGER messages_search_ai AFTER INSERT ON messages BEGIN
         INSERT INTO messages_search(rowid, message, alias, agency)
         VALUES (new.id, new.message,
                 (SELECT alias FROM capcodes WHERE id = new.alias_id),
                 (SELECT agency FROM capcodes WHERE id = new.alias_id));
       END""",
    """CREATE TRIGGER messages_search_au AFTER UPDATE ON messages BEGIN
         DELETE FROM messages_search WHERE rowid = old.id;
         INSERT INTO messages_search(rowid, message, alias, agency)
         VALUES (new.id, new.message,
                 (SELECT alias FROM capcodes WHERE id = new.alias_id),
                 (SELECT agency FROM capcodes WHERE id = new.alias_id));
       END""",
    """CREATE TRIGGER messages_search_ad AFTER DELETE ON messages BEGIN
         DELETE FROM messages_search WHERE rowid = old.id;
       END""",
    """CREATE TRIGGER capcodes_search_au AFTER UPDATE OF alias, agency
       ON capcodes BEGIN
         UPDATE messages_search SET alias = new.alias, agency = new.agency
         WHERE rowid IN (SELECT id FROM messages WHERE alias_id = new.id);
       END""",
    """CREATE TRIGGER capcodes_search_ad AFTER DELETE ON capcodes BEGIN
         UPDATE messages_search SET alias = NULL, agency = NULL
         WHERE rowid IN (SELECT id FROM messages WHERE alias_id = old.id);
       END""",
]

DROP_SQL = [
    'DROP TRIGGER IF EXISTS capcodes_search_ad',
    'DROP TRIGGER IF EXISTS capcodes_search_au',
    'DROP TRIGGER IF EXISTS messages_search_ad',
    'DROP TRIGGER IF EXISTS messages_search_au',
    'DROP TRIGGER IF EXISTS messages_search_ai',
    'DROP TABLE IF EXISTS messages_search',
]


class Migration(migrations.Migration):

    dependencies = [
        ('paging', '0001_initial'),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_SQL, reverse_sql=DROP_SQL),
    ]
