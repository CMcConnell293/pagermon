"""gunicorn access log without the Docker health checks.

The image HEALTHCHECK calls http://127.0.0.1:8000/healthz every 30 s.
A successful check from loopback is not logged. A failed check, or a
/healthz request from another address (e.g. an uptime monitor), is.
"""

from gunicorn.glogging import Logger


def is_local_health_check(resp, environ):
    status = resp.status
    if isinstance(status, str):
        status = status.split(None, 1)[0]
    return (environ.get('PATH_INFO') == '/healthz'
            and environ.get('REMOTE_ADDR') in ('127.0.0.1', '::1')
            and str(status) == '200')


class AccessLogger(Logger):

    def access(self, resp, req, environ, request_time):
        if is_local_health_check(resp, environ):
            return
        super().access(resp, req, environ, request_time)
