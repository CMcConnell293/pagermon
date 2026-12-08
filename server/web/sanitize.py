"""Sanitise admin-written HTML (front-page popup, D9).

An allow-list of simple formatting tags. No scripts, no event handlers,
no style attributes (the CSP blocks them anyway), and links get
rel="noopener noreferrer".
"""

import nh3

ALLOWED_TAGS = {'a', 'b', 'strong', 'i', 'em', 'u', 'p', 'br', 'ul', 'ol',
                'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote',
                'pre', 'code', 'hr', 'span', 'div'}
ALLOWED_ATTRIBUTES = {'a': {'href', 'title'}}
URL_SCHEMES = {'http', 'https', 'mailto'}


def clean_html(html):
    return nh3.clean(html or '', tags=ALLOWED_TAGS,
                     attributes=ALLOWED_ATTRIBUTES, url_schemes=URL_SCHEMES,
                     link_rel='noopener noreferrer')
