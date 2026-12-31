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
- Docker: import before the first `docker compose up`, because the first
  start creates an admin user (docs/DOCKER.md).

## Docker

| Area | Legacy | New |
|------|--------|-----|
| Image | `pagermon/pagermon` (Docker Hub, Node) | `ghcr.io/cmcconnell293/pagermon` (Python, amd64 + arm64) |
| Port | 3000 | 8000 |
| Data | `/config` (`config.json`, `messages.db`) | `/data` (`pagermon.db`, `secret_key`); settings live in the database |
| Hardening | non-root `node` user | uid 1000, read-only root file system, all capabilities dropped except `CHOWN`, `SETUID`, `SETGID`, `no-new-privileges` |
| First login | `admin` / `changeme` | random password printed once, or `PAGERMON_ADMIN_PASSWORD` |
| Compose file | `docker-compose.yml` (now `legacy/docker-compose.yml`) | `compose.yaml` |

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
| API key scopes | every key was admin | `ingest` keys may only POST messages; `aliases` keys may only read the alias feed |
| Valid API key when `apiSecurity` is off | ignored | used (full rows in HideCapcode mode) |
| Session POST to the API | no CSRF check | CSRF token needed; API-key requests do not need one |
| New: `GET /api/messages?since_id=N` | — | messages with id > N (for polling) |

## Plugin changes

| Plugin | Legacy | New |
|--------|--------|-----|
| Microsoft Teams, Twitter, Prowl | available | removed (services changed or closed) |
| All | a plugin error could lose the message | logged; the message is stored |
| MessageRepeat | forwarded every page, also duplicates and filtered ones | forwards stored messages only |
| AdvancedWebhook | first `/field/` only; raw text in JSON | every marker; JSON-escaped for JSON types |
| Telegram, Slack | `*`, `_`, `<` in a page broke the message | escaped |
| SMTP | TLS certificate never checked; page HTML not escaped | checked (new "allow invalid certificate" option); escaped |
| SMTP subject, Gotify/Pushover title | `null - null` without an alias | the address |
| Discord | any colour name | hex colours and basic names |
| Shell | `plugins/Shell/<id>.sh`; full server environment | `DATA_DIR/scripts/<id>.sh`; minimal environment; JSON also on stdin; 10 s limit; Linux only |

**Action for SMTP users with a self-signed relay certificate:** set
"Allow invalid certificate" in the SMTP plugin settings, or mail fails
(the error is in the log).

## Messages page

| Area | Legacy | New |
|------|--------|-----|
| Live updates | socket.io push | polling every 5 s (`PAGERMON_POLL_SECONDS`), page 1 only, as legacy |
| Message text | `<` and `>` shown as spaces; live messages inserted as HTML (XSS) | shown exactly, always as text |
| Highlight words (replaceText) | Bootstrap tooltip | browser tooltip (title) |
| External files | CDNs, Google Fonts, Font Awesome kit, Google Analytics | none; all files are served by PagerMon |
| Front-page popup HTML | raw | sanitised (no scripts, no styles) |
| `faKey`, Google Analytics settings | used | not used |

## Account pages

| Area | Legacy | New |
|------|--------|-----|
| Login, profile, password, register | JSON calls from AngularJS | HTML forms with CSRF tokens |
| Login throttle | express-brute, per IP | django-axes: 5 failures, then 15 minutes, per username + IP |
| Login errors | "User Disabled" showed that the account exists | one message for every failure |
| Sign Out | GET link (any site could sign you out) | the link posts a form |
| Password change | new password only | current password also needed; other sessions end |
| Password rules | at least 6 characters | at least 10 characters, not common, not like the username |
| Username/email checks while typing (`/auth/userCheck/...`) | open endpoints (showed which accounts exist) | removed; the form shows the error on save |
| After login | admin to `/admin`, user to `/` | same; a safe `next` URL wins |

## Admin pages (aliases, users)

| Area | Legacy | New |
|------|--------|-----|
| Pages | AngularJS + JSON admin API | HTML forms with CSRF tokens |
| Admin JSON API (`/api/capcodes/:id`, `/api/user...`, `/api/capcodeCheck`, `/api/capcodeImport`) | available | removed; `/api/capcodes` (list, create, update), `/api/capcodeRefresh` and `/api/capcodeExport` stay for import.js and scripts |
| Alias colour | colour picker | hex code or colour name, with a sample |
| Alias icon / colour values | any text | checked (Font Awesome name; `#rgb`, `#rrggbb` or a name) |
| Duplicate alias address | warning, then "Replace Existing" | not saved; "Edit Existing" link |
| CSV import | rows sent as JSON; no checks | file upload, max 2 MB / 10 000 rows; each row checked like the page; per-alias plugin settings kept when `pluginconf` is empty |
| User admin | could delete or demote yourself; only user 1 protected | you cannot delete, disable or demote yourself; the last active admin is kept |
| Admin password reset for a user | any password | password rules apply |

## Settings page

| Area | Legacy | New |
|------|--------|-----|
| Database, theme, Font Awesome kit, session secret, log rotation, Azure, Google Analytics | settings | removed (SQLite only, one theme, all files local, logs to stdout) |
| Log level | setting | env `PAGERMON_LOG_LEVEL` |
| "Restart needed" notes | some settings | none; changes apply at once |
| API keys | shown and editable in plain text | hash only; a new key shows one time; name, scope, prefix, last used; delete |
| Text/regex matching order | drag and drop | up/down arrows |
| Text/regex Replace mode | replacement shown as HTML | shown as text (radio text could inject HTML) |
| Front-page popup editor | rich-text editor (textAngular) | HTML text area with a preview; cleaned on save |
| Plugin password fields | shown in the page | never shown; empty keeps the current value |
| Required plugin settings | browser check only | checked on save when the plugin is enabled |
