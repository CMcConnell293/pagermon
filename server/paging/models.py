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
    # Alias source (D28). from_source: the source controls alias, agency,
    # icon and color. source_data: these fields as the source sent them,
    # None if the address is not in the source list.
    #   False, None  local            False, data  local, source differs
    #   True, data   synced           True, None   removed at the source
    from_source = models.BooleanField(default=False)
    source_data = models.JSONField(null=True, blank=True)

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


class AliasSource(models.Model):
    """The server this server gets aliases from (D28). One row, pk 1."""

    PK = 1

    url = models.CharField(max_length=500)
    apikey = models.CharField(max_length=200)
    interval = models.PositiveIntegerField(default=5)  # minutes
    enabled = models.BooleanField(default=True)
    # State. Times are Unix seconds; 0 is never / now due.
    next_check = models.BigIntegerField(default=0)
    last_check = models.BigIntegerField(default=0)
    last_success = models.BigIntegerField(default=0)
    last_error = models.TextField(blank=True, default='')
    etag = models.CharField(max_length=200, blank=True, default='')
    # Names the current sync run. A run that lost its token stores nothing.
    token = models.CharField(max_length=32, blank=True, default='')

    class Meta:
        db_table = 'alias_source'

    def __str__(self):
        return self.url


class AliasSyncEvent(models.Model):
    """One alias change made by a sync or by a source action."""

    time = models.BigIntegerField()
    address = models.CharField(max_length=255)
    action = models.CharField(max_length=20)
    detail = models.TextField(blank=True, default='')

    class Meta:
        db_table = 'alias_sync_events'

    def __str__(self):
        return '%s %s' % (self.address, self.action)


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
