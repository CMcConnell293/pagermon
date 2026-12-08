"""Content Security Policy header (docs/ARCHITECTURE.md §6).

All scripts, styles and fonts are vendored, so the policy allows only
this origin. No inline script: page data goes in a JSON block
(`json_script`), which the browser does not run. Inline style
attributes are blocked too; colours from the database are set from
JavaScript (element.style), which the policy allows.
"""

POLICY = '; '.join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])


class ContentSecurityPolicyMiddleware(object):

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault('Content-Security-Policy', POLICY)
        return response
