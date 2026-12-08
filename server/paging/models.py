"""Messages, capcodes (aliases) and stored settings.

Table names are the legacy names, so raw SQL (FTS5 triggers, alias
matching) reads the same as in the legacy code.
"""

from django.db import models


class Capcode(models.Model):
    """An alias for one pager address or an address pattern.

    `address` is an SQL LIKE pattern: '_' matches one character and
    '%' matches any run of characters (contract C3).
    """

    address = models.CharField(max_length=255, db_index=True)
    alias = models.TextField()
    agency = models.TextField(null=True, blank=True)
    icon = models.TextField(null=True, blank=True)
    color = models.TextField(null=True, blank=True)
    pluginconf = models.JSONField(default=dict, blank=True)
    ignore = models.BooleanField(default=False)

    class Meta:
        db_table = 'capcodes'

    def __str__(self):
        return '%s (%s)' % (self.alias, self.address)


class Message(models.Model):
    address = models.CharField(max_length=255)
    message = models.TextField()
    source = models.TextField()
    # Unix seconds, as legacy (contract C1/C2).
    timestamp = models.IntegerField(null=True)
    alias = models.ForeignKey(Capcode, null=True, blank=True,
                              on_delete=models.SET_NULL,
                              db_column='alias_id',
                              related_name='messages')

    class Meta:
        db_table = 'messages'
        indexes = [
            models.Index(fields=['address', 'id'], name='msg_index'),
            models.Index(fields=['timestamp', 'alias'],
                         name='msg_timestamp'),
        ]

    def __str__(self):
        return '%s: %s' % (self.address, self.message[:40])


class Setting(models.Model):
    """One stored setting. Keys are dotted, e.g. 'messages.pdwMode'.

    Use paging.settings_store to read and write; it applies defaults.
    """

    key = models.CharField(max_length=100, primary_key=True)
    value = models.JSONField()

    class Meta:
        db_table = 'settings'

    def __str__(self):
        return self.key
