"""Use legacy JavaScript regex settings with Python `re`.

Legacy plugins ran `new RegExp(pattern)` (no flags) and
`string.replace(regex, replacement)` (first match only). Most patterns
are the same in both languages. These differences are translated:

  pattern      (?<name>...)  ->  (?P<name>...)
               \\k<name>      ->  (?P=name)
  replacement  $1 $12        ->  \\g<1> \\g<12>
               $&            ->  \\g<0>
               $<name>       ->  \\g<name>
               $$            ->  $
               \\             ->  \\\\  (literal in JS)

A pattern that does not compile raises re.error; the caller logs it.

Note: Python `re` has no time limit. A badly written pattern can be slow
on a long message. Patterns come from the admin, messages from radio.
"""

import re

_NAMED_GROUP = re.compile(r'\(\?<(?![=!])([A-Za-z_][A-Za-z0-9_]*)>')
_BACKREF = re.compile(r'\\k<([A-Za-z_][A-Za-z0-9_]*)>')
_REPL_TOKEN = re.compile(r'\$(\$|&|\d{1,2}|<[A-Za-z_][A-Za-z0-9_]*>)')

_cache = {}


def compile_js(pattern):
    """Compile a JS regex pattern string (cached)."""
    compiled = _cache.get(pattern)
    if compiled is None:
        python = _BACKREF.sub(r'(?P=\1)', _NAMED_GROUP.sub(r'(?P<\1>',
                                                           pattern))
        compiled = re.compile(python)
        if len(_cache) > 256:
            _cache.clear()
        _cache[pattern] = compiled
    return compiled


def js_replacement(replacement):
    """Translate a JS replacement string to a Python re template."""
    out = []
    pos = 0
    text = replacement or ''
    for match in _REPL_TOKEN.finditer(text):
        out.append(text[pos:match.start()].replace('\\', '\\\\'))
        token = match.group(1)
        if token == '$':
            out.append('$')
        elif token == '&':
            out.append(r'\g<0>')
        elif token.startswith('<'):
            out.append(r'\g' + token)
        else:
            out.append(r'\g<%s>' % token)
        pos = match.end()
    out.append(text[pos:].replace('\\', '\\\\'))
    return ''.join(out)


def replace_first(pattern, replacement, text):
    """JS text.replace(new RegExp(pattern), replacement)."""
    regex = compile_js(pattern)
    try:
        return regex.sub(js_replacement(replacement), text, count=1)
    except (re.error, IndexError):
        # JS leaves '$3' as text when group 3 does not exist.
        return regex.sub(lambda m: replacement or '', text, count=1)
