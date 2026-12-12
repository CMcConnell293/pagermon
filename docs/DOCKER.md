# Running PagerMon in Docker

The image holds the server only. The reader (`reader/`) runs on the
host, next to the SDR (see `reader/README.md`).

Image: `ghcr.io/cmcconnell293/pagermon` (linux/amd64, linux/arm64).

| Tag | Meaning |
|-----|---------|
| `hardened` | Latest build of the `hardened` branch |
| `sha-<commit>` | One commit (use this to pin) |
| `1.2.3`, `1.2`, `latest` | Release tags `v1.2.3` |

Every Monday the `hardened` image and the newest release are built
again with the newest base image (Debian and Python security fixes),
after the tests pass. Run `docker compose pull && docker compose up -d`
to get them.

## Quick start

```
mkdir pagermon && cd pagermon
curl -O https://raw.githubusercontent.com/CMcConnell293/pagermon/hardened/compose.yaml
# edit TZ and the other environment lines
docker compose up -d
docker compose logs pagermon      # the first admin password, shown once
```

Open `http://<host>:8000/`, sign in, and change the password
(your name > Reset Password).

To build the image from a clone instead of pulling it:
`docker build -t ghcr.io/cmcconnell293/pagermon:hardened ./server`, then
`docker compose up -d`.

## Data

All state is in `./data` (the `/data` volume):

| File | Content |
|------|---------|
| `pagermon.db` (+ `-wal`, `-shm`) | Messages, aliases, users, settings, API keys (hashes) |
| `secret_key` | Session signing key (made on the first start) |

Back up the whole directory. For a consistent copy while the server
runs (as the app user; root in the container cannot write to `/data`):

```
docker compose exec -u 1000 pagermon python -c "import sqlite3; \
  sqlite3.connect('/data/pagermon.db').backup(sqlite3.connect('/data/backup.db'))"
```

Or stop the container first.

On the first start the entry point gives `./data` and all files in it to
the app user (uid 1000); then the app sets the folder to mode 0700. Files
you add later (as root on the host) must be readable by uid 1000, or run
`sudo chown -R 1000:1000 data`.

## Environment

| Variable | Default | Use |
|----------|---------|-----|
| `TZ` | UTC | IANA name, e.g. `Australia/Sydney`: times in the logs and on the admin pages. The Messages page uses the browser time zone. |
| `PAGERMON_ALLOWED_HOSTS` | all | Host names, comma-separated |
| `PAGERMON_HTTPS` | off | `1` behind a TLS proxy (secure cookies, trusts `X-Forwarded-Proto`) |
| `PAGERMON_CSRF_TRUSTED_ORIGINS` | none | e.g. `https://pager.example.org` behind a proxy |
| `PAGERMON_FORWARDED_ALLOW_IPS` | `127.0.0.1` | Proxy addresses that gunicorn trusts |
| `PAGERMON_ADMIN_USER` / `PAGERMON_ADMIN_PASSWORD` | `admin` / random | First admin only (see below) |
| `PAGERMON_WORKERS` | 2 | gunicorn worker processes (4 threads each) |
| `PAGERMON_LOG_LEVEL` | INFO | |
| `PAGERMON_SECRET_KEY` | file | Set to override `secret_key` |

## First admin

On each start, if there is no active admin, the container makes one:

- With `PAGERMON_ADMIN_PASSWORD` set: that password (it must pass the
  password checks). Remove the variable after the first start.
- Without it: a random password, printed one time in the log. Copy it
  at once: the log is deleted when the container is made again (for
  example after an image update), and the log size limit also removes
  old lines. To set a new password later:
  `docker compose run --rm pagermon manage changepassword <user>`.

If a user with that name already exists but is not an admin, the start
stops with an error. Set `PAGERMON_ADMIN_USER` to another name.

## Logs

PagerMon writes its log to standard output, and Docker keeps it.
`compose.yaml` limits it to 5 files of 10 MB (`logging:`); the oldest
lines are removed first. Read it with `docker compose logs pagermon`.
An install from source logs to the systemd journal instead.

## Import a legacy PagerMon (do this before the first start)

The import needs an empty database, and the first start creates an
admin user. So import first:

```
mkdir -p data/legacy
cp /old/data/messages.db /old/data/config.json data/legacy/   # legacy ./data (= /config)
docker compose run --rm pagermon manage migrate
docker compose run --rm pagermon manage import_legacy \
    --db /data/legacy/messages.db --config /data/legacy/config.json
docker compose up -d
```

The imported admins keep their passwords, so no new admin is made.
See `MIGRATING.md` for what changes. Delete `data/legacy` when done
(the old config holds plaintext API keys).

## Other commands

```
docker compose run --rm pagermon manage create_apikey reader   # ingest key for the reader
docker compose run --rm pagermon manage help
```

## Hardening in compose.yaml

| Setting | Why |
|---------|-----|
| `init: true` | Reaps Shell plugin child processes (D18) |
| `read_only: true` + `tmpfs: /tmp` | Only `/data` and `/tmp` are writable |
| `cap_drop: ALL`, add `CHOWN`, `SETUID`, `SETGID` | Root in the container can only fix `/data` ownership and drop to uid 1000 |
| `no-new-privileges` | No privilege gain after the drop |

The server listens on port 8000 without TLS. For access outside your
LAN, put it behind a TLS proxy and set `PAGERMON_HTTPS=1`. Then publish
the port on loopback only (`"127.0.0.1:8000:8000"`), so that clients
cannot bypass the proxy and send their own `X-Forwarded-Proto`.

The Shell plugin runs `/data/scripts/<alias id>.sh` with `sh`, as
uid 1000. The image is Debian slim: it has `sh` and Python, not curl.
