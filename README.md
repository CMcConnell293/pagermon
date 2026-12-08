# PagerMon (hardened fork)

PagerMon receives pager messages decoded by
[multimon-ng](https://github.com/EliasOenal/multimon-ng) and shows them on a
web page, with aliases, search and notifications.

This is a hardened rewrite of [pagermon/pagermon](https://github.com/pagermon/pagermon)
(v0.3.x). It keeps the look, the API and the data of the original, and
replaces the Node 12 stack with Python 3 and Django 5.2 LTS. It is made for
a local network, with SQLite, in Docker.

## Features

- Aliases for capcodes: name, agency, colour, Font Awesome icon, wildcards
  (`_`, `%`), ignore list, CSV import and export
- Live Messages page with search, paging, capcode and agency filters,
  keyword highlighting and browser notifications
- Duplicate message filter
- Users with admin and user roles; registration on or off
- Settings page; changes apply at once
- API keys with a scope (`ingest`: send messages only; `admin`)
- Plugins: Filter, RegexReplace, MessageRepeat, Simple and Advanced
  Webhook, Gotify, Pushover, Telegram, Discord, Slack, SMTP, Shell
  ([docs/PLUGINS.md](docs/PLUGINS.md))
- Reader for POCSAG and FLEX, with a disk spool so that no page is lost
  when the server is down
- Import of a legacy PagerMon database and `config.json`

Removed from the original: MySQL and Oracle, EAS, the Teams, Twitter and
Prowl plugins, themes, Azure and Google Analytics.

## Quick start (Docker)

```
mkdir pagermon && cd pagermon
curl -fsSLO https://raw.githubusercontent.com/CMcConnell293/pagermon/hardened/compose.yaml
docker compose up -d
docker compose logs pagermon      # the first admin password, shown once
```

Open `http://<host>:8000/`. Image: `ghcr.io/cmcconnell293/pagermon`
(amd64, arm64). Settings, backups, upgrades and the legacy import:
[docs/DOCKER.md](docs/DOCKER.md).

## Reader

The reader runs on the computer with the SDR dongle:
`rtl_fm | multimon-ng | pagermon_reader.py`. It needs Python 3 only (no
packages). A systemd unit is included. See [reader/README.md](reader/README.md).

```
python3 manage.py create_apikey rx1                      # from source
docker compose run --rm pagermon manage create_apikey rx1  # Docker
```

## Install from source (Debian 13, Raspberry Pi)

On Debian 13 (amd64, arm64) or 64-bit Raspberry Pi OS, with systemd:

```
git clone -b v1.0.1 https://github.com/CMcConnell293/pagermon
cd pagermon
sudo ./install.sh                 # add --with-reader for the SDR reader
```

Run it again to upgrade. Python packages are installed only as the pinned,
hash-checked wheels. Details, settings, rollback and uninstall:
[docs/SOURCE.md](docs/SOURCE.md).

For development (Python 3.13):

```
cd server
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export PAGERMON_DATA_DIR=$PWD/data
python manage.py migrate && python manage.py ensure_admin
python manage.py runserver
```

## Upgrade from the original PagerMon

Import the old `messages.db` and `config.json` into a new, empty
database. Users keep their passwords. API changes and removed features
are listed in [docs/MIGRATING.md](docs/MIGRATING.md).

## API

| Method | Path | Auth |
|--------|------|------|
| POST | `/api/messages` | API key (`apikey` header), `ingest` or `admin` |
| GET | `/api/messages`, `/api/messages/<id>`, `/api/messageSearch` | Open, or as set on the Settings page |
| GET/POST | `/api/capcodes`, `/api/capcodeRefresh`, `/api/capcodeExport` | Admin |

## Tests

```
cd server && python manage.py test                       # server
python3 -m unittest discover -s reader/tests -t reader   # reader (repo root)
python3 -m contract.runner check --adapter django --server-dir server
```

The contract check runs the 71 steps recorded from the original server
against this one. Intended differences are in `contract/changes.json`.
Design decisions: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Versions

[SemVer](https://semver.org/). See [CHANGELOG.md](CHANGELOG.md). Tag
`vX.Y.Z` to publish the image tags `X.Y.Z`, `X.Y` and `latest`.

## Credits and licence

Based on [PagerMon](https://github.com/pagermon/pagermon) by its
[contributors](https://github.com/pagermon/pagermon/graphs/contributors).
The Unlicense, as the original ([LICENSE](LICENSE)). Vendored front-end
files keep their own licences
([server/web/static/vendor/VENDOR.md](server/web/static/vendor/VENDOR.md)).
