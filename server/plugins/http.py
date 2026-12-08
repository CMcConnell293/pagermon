"""Small HTTP POST helper for plugins (stdlib only).

Only http and https URLs are allowed: urllib also opens file:// and
ftp:// URLs, and a plugin URL comes from settings.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from plugins.base import PluginError

TIMEOUT = 5  # seconds, as legacy (axios timeout 5000 ms)
USER_AGENT = 'PagerMon'


def check_url(url):
    parts = urllib.parse.urlsplit(str(url or ''))
    if parts.scheme not in ('http', 'https') or not parts.netloc:
        raise PluginError('URL must start with http:// or https://: %r'
                          % url)
    return url


def post(url, body, content_type, headers=None, timeout=TIMEOUT):
    """POST bytes. Return (status, response_text). Raise PluginError."""
    check_url(url)
    all_headers = {'Content-Type': content_type, 'User-Agent': USER_AGENT}
    all_headers.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=all_headers,
                                 method='POST')
    opener = urllib.request.build_opener(_SameSchemeRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read(65536).decode('utf-8', 'replace')
    except urllib.error.HTTPError as err:
        text = err.read(2048).decode('utf-8', 'replace')
        raise PluginError('HTTP %s from %s: %s' % (err.code, _host(url),
                                                   text[:300]))
    except (urllib.error.URLError, OSError, ValueError) as err:
        raise PluginError('POST to %s failed: %s' % (_host(url), err))


def post_json(url, payload, headers=None, timeout=TIMEOUT):
    return post(url, json.dumps(payload).encode('utf-8'),
                'application/json', headers, timeout)


def post_form(url, fields, headers=None, timeout=TIMEOUT):
    body = urllib.parse.urlencode(fields).encode('utf-8')
    return post(url, body, 'application/x-www-form-urlencoded', headers,
                timeout)


def _host(url):
    """Log the host only: webhook URLs often hold a secret token."""
    return urllib.parse.urlsplit(url).netloc


class _SameSchemeRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to http/https URLs."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)
