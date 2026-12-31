# PagerMon (hardened fork) — Architecture

Status: draft 2 (2026-12-08). This file records the decisions for the
rewrite. Change it when a decision changes.

## 1. Decisions

| ID  | Decision |
|-----|----------|
| D1  | Server: Python 3 + Django 5.2 LTS (security fixes until April 2028). Next step: Django 6.2. |
| D2  | Database: SQLite only. MySQL, Oracle and knex are removed. |
| D3  | Live UI updates: polling with `GET /api/messages?since_id=N`. No socket.io, no SSE. |
| D4  | Plugins kept: Filter, RegexReplace, MessageRepeat, SimpleWebhook, AdvancedWebhook, Gotify, Pushover, SMTP, Telegram, Discord (webhook), Slack (webhook), Shell (Linux only), Template (docs). Removed: Microsoft Teams (O365 connectors are off), Twitter, Prowl. |
| D5  | The decoder client is in scope: a Python reader with the stdlib only. |
| D6  | The UI keeps the current look and function. The project owner makes all look decisions. |
| D7  | After plugins run on an in-process thread pool, best effort, as today. No outbox. |
| D8  | Login throttle: `django-axes`. |
| D9  | Front-page popup: HTML, sanitised with an allow-list (`nh3`). |
| D10 | EAS (US/Canada SAME) decode is removed. |
| D11 | This file lives in the repo. |
| D12 | `GET /api/messages/:id` returns an array in all modes (legacy: an object in HideCapcode mode for non-admin callers). Breaking change, listed in MIGRATING.md. |
| D13 | Legacy code moves to `legacy/server` and `legacy/client`. It stays until the new server passes the contract tests. |
| D14 | `POST /api/messages` without a valid `datetime` stores the receive time (legacy stored 1). |
| D15 | Plugin secrets stay in the settings table in the data directory (mode 0700), editable in the UI. |
| D16 | Shell plugin: legacy argv (`$1` address, `$2` message, `$3` JSON) and the JSON on stdin. |
| D17 | After-plugin pool: 4 workers, 200 queued jobs max; HTTP 5 s, SMTP 10 s, Shell 10 s. |
| D18 | The container runs with an init process (reaps stopped Shell children). |
| D19 | UI: server-rendered page + small vanilla JS (no htmx, no jQuery, no build step). Vendored: Bootswatch Paper 3.3.7 CSS, Roboto, Font Awesome 5.15.4 Free + v4 shims (server/web/static/vendor/VENDOR.md). |
| D20 | Static files by WhiteNoise; admin HTML sanitised by nh3. CSP without inline script or style. |
| D21 | Reader spool: `spool/` next to the reader script (`--spool-dir` to change). The systemd unit uses `/var/lib/pagermon-reader/spool`. Reader runs on the host, not in a container (owner, 2026-12-08). |
| D22 | Dependabot (`.github/dependabot.yml`): weekly PRs for pip (minor/patch grouped; Django 5.2.x patches only, LTS) and GitHub Actions (SHA pins). The base image tag moves; the weekly rebuild takes its fixes. |
| D23 | Install from source: `install.sh` for Debian 13 amd64/arm64 (incl. 64-bit Raspberry Pi OS; no 32-bit: no bcrypt wheel). Releases in `/opt/pagermon/releases/<time>` switched by the `current` symlink (a venv cannot move); systemd units; settings in `/etc/pagermon`. `requirements.txt` has hashes (pip-compile from `requirements.in`); the installer adds `--only-binary`. CI tests it with systemd on amd64 and arm64. |
| D24 | The duplicate check compares the text **after** the before plugins (legacy: the raw text, before the plugins). Thus a RegexReplace rule can make copies the same, for example `^\d+ (?=\S+ - \d{2}-\d{6} - )` removes the leading transmission sequence number that multiple transmitters add ("58 SWRUGBY7 - ..." / "59 SWRUGBY7 - ..."). The stored and forwarded text is the changed text. Test: `test_duplicate_check_uses_text_after_regex_replace` (owner, 2026-12-12). |
| D25 | Duplicate key (fork setting, not in legacy): `messages.duplicateKeyRegex` / `messages.duplicateKeyReplace` (JS regex, first match, as RegexReplace). When set, the duplicate check compares the texts after this replace, on the same capcode in the limit/time window (keys made at check time, in the write transaction; no schema change). The stored and forwarded text is **not** changed, and the first copy is kept. Use it instead of a RegexReplace rule (D24) when the full text must stay, for example the appliance code (`SHAPPIN1` / `SHAPPINP`). Fallback to the exact compare, with a log line: a bad regex (error), or limit and time both 0 (warning; the form refuses it). A page is never dropped because of a config error. Known limit: the regex runs while the SQLite write lock is held, so a very slow regex delays all ingest. Tests: `DuplicateKeyTests`, settings form tests (owner, 2026-12-13). |
| D26 | Duplicate scope (fork setting, not in legacy): `messages.duplicateScope` = `address` (default, legacy: same capcode) or `all`. With `all`, a page is a duplicate of a recent page on **any** capcode in the limit/time window, so one page sent to many capcodes (group, brigade, FCO, duty officer pagers) is stored and forwarded once. The first copy wins, with its capcode and alias; the other capcodes are not recorded. With a key that removes only the sequence number (`^\d+ `), the vehicle code stays in the compare, so one page per vehicle is kept. Known limits: if the first copy is on an unknown capcode or on an alias without a plugin, the plugins get nothing for that page (owner accepted, 2026-12-13); a decode error in the vehicle code makes a second page. `all` needs a limit or time (form refuses; at runtime: warning, same capcode used). Tests: `DuplicateScopeTests` (owner, 2026-12-13). |
| D27 | Copies of after plugins (fork feature, not in legacy). The default instance keeps the plain plugin name as its key (legacy shape); a copy is `<Name>#<n>` (n 2-999) in `plugins` and in each alias `pluginconf`, label in `_label`. Numbers come from the server (`plugins.nextCopy`, never from the browser) and are not used again after a delete, so stale alias settings cannot enable a new copy. Delete removes the copy and its alias settings in one transaction. At most 20 copies per plugin; copies run after the plugin in number order, one queue job each. Before plugins have no copies (order and loop rules). Legacy import warns on unknown plugin keys (hand-made `Telegram2.js` copies); they are kept but do not run. Known limit: two admins who add a copy at the same time can get the same number; the last save wins (same lost-update limit as the rest of the Settings page). Tests: `CopyTests`, `PluginCopyTests`, `AliasPluginCopyTests` (owner, 2026-12-20). |
| D28 | Alias source (fork feature, not in legacy; docs/ALIAS_SOURCE.md). Pull, not push: a subscriber needs only a key that reads aliases, and the source holds no key of another server. One source per server. The source controls `alias`, `agency`, `icon`, `color`; `pluginconf` and `ignore` are always local. A local alias with the same address stays local until an admin selects "Use Source". An alias removed at the source is marked, never deleted. The feed has only local aliases (no chains, no loops). A new alias copies `pluginconf` and `ignore` from the local wildcard alias that matched its address before, so a sync does not change which pages are stored and notified. An empty or incorrect list is refused as a whole. Each gunicorn worker has one thread (`post_worker_init`); a claim in `alias_source` (next check time and run token) lets one worker do each check, and a run that lost its token stores nothing. The download has no open transaction. Old messages are linked again in one short transaction per address, see D29. Migration 0003 uses plain `ALTER TABLE`: a Django table rebuild of `capcodes` fails because of the search triggers. Tests: `test_alias_source.py`, `test_alias_source_pages.py` (owner, 2026-12-31). |
| D29 | Refresh Aliases (button and `POST /api/capcodeRefresh`) links messages again address by address, in short transactions. The legacy single UPDATE held the write lock for 25 s with 200,000 messages and 3,000 aliases, more than the 20 s lock timeout of ingest, so pages could be lost. Same result; the legacy SQL stays in the test as the reference. `aliases.refreshRequired` is cleared before the work and set again on a failure, so an alias change during a refresh is not missed. Not atomic: after a stop in the middle, refresh again. Tests: `RelinkTests` (owner, 2026-12-31). |

## 2. Contracts that must not change

Each contract has tests in `contract/` (see §8).

| ID | Contract | Users |
|----|----------|-------|
| C1 | `POST /api/messages` and `/post/messages`. Header `apikey`. Body form-encoded or JSON: `address`, `message`, `datetime` (unix s), `source`, optional `UUID`. Response: new id as text, or `Ignoring duplicate` / `Ignoring filtered`. | reader.js, pdw2pagermon.py, psclient.ps1, MessageRepeat |
| C2 | `GET /api/messages`, `/api/messages/:id`, `/api/messageSearch` with `page`, `limit`, `q`, `agency`, `address`, `alias`. | Dashboards, scripts |
| C3 | Alias matching: `message.address LIKE capcode.address` (`_` and `%` are wildcards). The most specific capcode wins. | All alias data |
| C4 | Capcode CSV columns `id,address,alias,agency,icon,color,pluginconf,ignore`. | import.js, backups, PDW filters.ini |
| C5 | A legacy `messages.db` imports with no data loss. | All installs |

New behaviour is additive only. The known legacy bugs that the new
server fixes are listed, with a reason, in `contract/changes.json`.

## 3. Repository layout (target)

```
server/      Django project: pagermon/ (settings), paging/ (messages,
             capcodes; the name avoids django.contrib.messages), accounts/,
             plugins/, web/ (templates, views), static/vendor/,
             management/commands/ (import_legacy, create_apikey,
             rebuild_search, ensure_admin); Dockerfile,
             docker-entrypoint.sh, gunicorn.conf.py
reader/      Python decoder client (runs on the host)
compose.yaml Docker Compose file for the server image (docs/DOCKER.md)
contract/    Contract tests (server-agnostic) and legacy fixtures
docs/        ARCHITECTURE.md, MIGRATING.md, PLUGINS.md
legacy/      The legacy Node server and client (D13). Removed after parity.
```

## 4. Data model and migration (`manage.py import_legacy`)

The import reads the legacy files. It does not change them.

| Legacy | New | Note |
|--------|-----|------|
| `messages` | `Message`, same columns, index on `timestamp` | |
| `capcodes.pluginconf` (text) | `JSONField` | Bad JSON -> `{}` and a log line. Legacy also stores the text `null`. |
| `users.password` (bcryptjs `$2a$`) | Django password with `bcrypt$` prefix | Tested: Django 5.2 `BCryptPasswordHasher` verifies `$2a$08$` and rehashes to PBKDF2 at login. |
| `users.lastlogondate` | `last_login` | Two formats in legacy data: `YYYY-MM-DD HH:mm:ss` (auth.js:94) and epoch ms (auth.js:168). |
| `messages_search_index` (FTS3) | FTS5, triggers on `messages` and `capcodes` | Legacy index goes stale when a capcode is renamed. |
| `config.json` `auth.keys` | `ApiKey` (hash, prefix, scope `ingest`/`aliases`/`admin`) | Imported keys get scope `admin`. |
| other `config.json` | `Setting` model + env vars for secrets | |
| `sessions.db` | not imported | Users log in again. |

SQLite: WAL, `busy_timeout`, Django `transaction_mode="IMMEDIATE"`.

## 5. Flows

Ingest (C1): API key check (hash, `hmac.compare_digest`) -> form
validation -> before plugins in series (Filter, RegexReplace,
MessageRepeat), each in try/except -> one IMMEDIATE transaction for the
duplicate check, alias lookup (bound parameters) and insert ->
`transaction.on_commit` puts after plugins on a bounded thread pool with
a timeout per plugin -> response.

Read (C2): one projection function for HideCapcode / PDW / admin view.
No module-level state. Search pages in SQL.

Known limit (D7): after plugins in the queue are lost if the process
restarts. This is the same as legacy.

## 6. Security model

- Templates escape all output. JS builds message DOM with `textContent`.
- CSP `default-src 'self'`, no inline script. All assets are vendored.
- CSRF on session routes. API-key routes do not use cookies.
- `django-axes` login throttle.
- First run: generate `SECRET_KEY` into `/data`; random admin password
  printed once (or from env). No secrets in the repo.
- Shell plugin: name `^[A-Za-z0-9_-]+$`, file in `/data/scripts`, fixed
  argv, message as JSON on stdin, timeout.
- Container: non-root, read-only root filesystem except `/data`.

## 7. Frontend

Server-rendered Django templates, vendored Bootswatch Paper (Bootstrap 3)
CSS, Roboto and Font Awesome 5.15.4 Free, and small vanilla JS files
(D19). Widget replacements (popovers, colour picker, sortable list) need
owner approval for look.

## 8. Tests

1. Contract tests: `contract/` records the legacy server
   (`contract/fixtures/legacy.json`) and checks a server against it.
2. Migration test with a real `messages.db`.
3. Hostile-input tests (RF data is attacker-controlled).
4. Concurrency tests (parallel duplicate POSTs).
5. Reader golden files from `multimon-ng` output.

## 9. Phases

1. Done: contract fixtures (71 steps).
2. Done: Django skeleton, models, `import_legacy`, Django adapter.
3. Done: ingest and read API; capcode list/create/refresh/export. The
   contract check passes (0 failures, with `contract/changes.json`).
   `contract/concurrency.py` checks parallel duplicate POSTs.
4. Done: plugins (docs/PLUGINS.md).
5. UI pages, one by one, with owner review. Done: Messages page,
   account pages (login, logout, profile, password, register), admin
   landing, aliases, users, settings (all UI pages done). Remaining admin API
   (users, capcode detail/delete/import) as the UI needs it.
6. Done: reader (reader/; spool next to the script, D21).
7. Done: Docker image (Debian slim, gunicorn, uid 1000, read-only root
   file system), compose.yaml, GHCR multi-arch build
   (.github/workflows/hardened-image.yml), docs/DOCKER.md.
