"""Background thread that does the alias source checks (D28).

gunicorn.conf.py starts it in each worker. The claim in
alias_source.run() lets only one worker do each check, so there is no
leader and no lock file. manage.py commands and tests do not start it.
"""

import logging
import random
import threading

from django.db import connections

from paging import alias_source

log = logging.getLogger(__name__)
TICK = 15   # seconds between "is it due?" reads

_stop = threading.Event()
_thread = None


def tick():
    """One look. Never raises: the thread must stay alive."""
    try:
        alias_source.run()
    except alias_source.SyncError:
        pass   # Logged and stored by run().
    except Exception:
        log.exception('Alias source check failed')
    finally:
        connections.close_all()   # This thread's connections only.


def _loop():
    while not _stop.wait(TICK + random.uniform(0, 5)):
        tick()


def start():
    global _thread
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_loop, name='alias-source',
                                   daemon=True)
        _thread.start()
