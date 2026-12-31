"""gunicorn settings for the PagerMon container (env overrides)."""

import os

bind = '0.0.0.0:%s' % os.environ.get('PAGERMON_PORT', '8000')
# SQLite allows one writer at a time; a few workers with threads is
# plenty for a pager site. Each worker has its own plugin pool (D17).
workers = int(os.environ.get('PAGERMON_WORKERS', '2'))
threads = int(os.environ.get('PAGERMON_THREADS', '4'))
worker_class = 'gthread'
timeout = 60
graceful_timeout = 20
# The root filesystem is read-only in compose; /dev/shm is writable.
worker_tmp_dir = '/dev/shm'
accesslog = '-'
errorlog = '-'
# Behind a reverse proxy on the same host only.
forwarded_allow_ips = os.environ.get('PAGERMON_FORWARDED_ALLOW_IPS',
                                     '127.0.0.1')
# gunicorn 27 control socket: not used, and $HOME is not writable.
control_socket_disable = True
# Do not log successful Docker health checks (every 30 s).
logger_class = 'pagermon.gunicorn_logging.AccessLogger'


def post_worker_init(worker):
    """Each worker has the alias sync thread; a database claim lets only
    one of them do each check (D28)."""
    from paging import alias_scheduler
    alias_scheduler.start()
