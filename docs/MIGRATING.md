# Migrating from legacy PagerMon (v0.3.x)

This file lists what changes for users and API clients. It grows with
each phase.

## Data import

```
python manage.py migrate
python manage.py import_legacy --db /old/messages.db \
    --config /old/config/config.json
```

- The legacy files are opened read-only.
- The target database must be empty. The import is one transaction.
- Users keep their passwords. They must log in again (sessions are not
  imported).
- Imported API keys get the `admin` scope, as in legacy. Make new
  ingest-only keys for decoders: `python manage.py create_apikey reader`.
- The legacy example keys (`reallylongkeythatneedstobechanged`,
  `whydoyouneedtwokeys`) are never imported.
- Settings for the removed plugins (Microsoft Teams, Twitter, Prowl) are
  not imported.
- MySQL and Oracle databases are not supported.

## API changes

| Area | Legacy | New |
|------|--------|-----|
| `GET /api/messages/:id` in HideCapcode mode, not admin | an object | an array, as in all other modes (**breaking**) |
| `GET /api/messages/:id` for a message of an ignored capcode | the message | `{}` |
| `GET /api/messages/:id` in PDW mode | always `{}` | the message, if it has an alias |
| `GET /api/messages/:id` in HideCapcode mode, missing id | HTTP 500 | `[]` |
| `POST /api/messages` without `datetime` (or invalid) | stored as `1` (1970) | stored as the receive time |
| `POST /api/messages` with `"` in `address` | HTTP 500 with an SQL error | stored |
| `GET /api/messages` after another client asked for page 2 | could return an empty list | correct list |
| `limit` of 0, negative or not a number | used as is | `defaultLimit` |
| `messageSearch` with `address` and `agency` together | `address OR (source AND agency)` | `(address OR source) AND agency` |
| `messageSearch` `q` | raw FTS3 syntax; bad syntax gave HTTP 500 | words (all must match); `word*` for prefix |
| Capcode `pluginconf` that was NULL | `null` | `"{}"` |
| API key scopes | every key was admin | `ingest` keys may only POST messages |
| Valid API key when `apiSecurity` is off | ignored | used (full rows in HideCapcode mode) |
| Session POST to the API | no CSRF check | CSRF token needed; API-key requests do not need one |
| New: `GET /api/messages?since_id=N` | — | messages with id > N (for polling) |
