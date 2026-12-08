"""Plugin hook points for the ingest pipeline.

Phase 4 (plugins) fills these in. Until then they change nothing, so the
pipeline and its tests already have the final shape:

- run_before(data) may change the message dict, set an alias id, or
  mark it ignored. It runs inside the request, before the transaction.
- schedule_after(message_id) runs after the transaction commits.
"""


def run_before(data):
    """Return (data, ignore, alias_override)."""
    return data, False, None


def schedule_after(message_id):
    return None
