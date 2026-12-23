# Install from source (Debian 13, Raspberry Pi)

`install.sh` installs and upgrades PagerMon from a checkout of this
repository, with systemd. For Docker, see `DOCKER.md`.

Supported: Debian 13 (trixie) on amd64 or arm64. This includes the
64-bit Raspberry Pi OS (Pi 3, 4, 5, Zero 2 W). Not supported: 32-bit
Raspberry Pi OS (bcrypt has no 32-bit ARM wheel, and the installer does
not compile code). CI tests the installer on Debian 13 amd64 and arm64.

## Install

```
sudo apt install git
git clone -b v1.0.4 https://github.com/CMcConnell293/pagermon
cd pagermon
sudo ./install.sh                 # server only
sudo ./install.sh --with-reader   # server + reader (SDR on this machine)
```

At the end the script shows the URL and the first admin user and
password (one time). Sign in and change the password. If you lose it:
`sudo journalctl -u pagermon | grep -A1 username`.

What it does:

| Step | Result |
|------|--------|
| Debian packages | `python3`, `python3-venv` (+ `rtl-sdr`, `multimon-ng`, `sox` with `--with-reader`) |
| User | `pagermon` (system user, no login) |
| Code | `/opt/pagermon/releases/<time>/app`, owned by root, read-only for the service |
| Python packages | `/opt/pagermon/releases/<time>/venv`. Only the pinned versions, only wheels, and only if the file hash is the one in `server/requirements.txt`. |
| Active release | `/opt/pagermon/current` (symlink) |
| Settings | `/etc/pagermon/pagermon.env` (made once; never overwritten) |
| Data | `/var/lib/pagermon` (mode 0700): database, secret key, Shell plugin scripts |
| Service | `pagermon.service`: database migrations and first admin, then gunicorn on port 8000. Restarts after a failure. Hardened (`systemd-analyze security pagermon`). |

## Settings

Edit `/etc/pagermon/pagermon.env`, then `sudo systemctl restart pagermon`.
`TZ` is set from the system time zone at install. Other variables: see
"Environment" in `DOCKER.md` (the same names). Do not set
`PAGERMON_DATA_DIR`; the service uses `/var/lib/pagermon`.

To change the unit, use `sudo systemctl edit pagermon` (a drop-in file).
The installer overwrites `/etc/systemd/system/pagermon.service`.

## Reader

With `--with-reader`, the installer also:

- installs `/opt/pagermon-reader` and `pagermon-reader.service` (user
  `pagermon-reader`, group `plugdev` for the SDR),
- makes `/etc/pagermon-reader/config.json` with a new **ingest** API key
  for the local server (made once),
- makes `/etc/pagermon-reader/reader.env` for the radio settings.

It does not start the reader. Set the frequency first:

```
sudoedit /etc/pagermon-reader/reader.env   # PAGERMON_FREQUENCY=...
rtl_test -t                                # SDR found?
sudo systemctl start pagermon-reader
journalctl -u pagermon-reader -f
```

If pages are missed, see "Missed pages" in `reader/README.md`.

For a reader on another machine (for example a Pi next to the aerial),
follow `reader/README.md` and use an ingest key from the server.

## Upgrade

```
cd pagermon
git fetch --tags && git checkout v1.0.2     # or: git pull
sudo ./install.sh                           # add --with-reader if used
```

The script builds a new release, switches `current`, and restarts the
service (and the reader, if it runs). Settings, data and the reader
config are kept. It keeps the newest 2 releases.

Python package security fixes: install a new PagerMon release (Dependabot
updates the pins in the repository). OS, Python and SQLite fixes: `apt
upgrade`, then `sudo systemctl restart pagermon`.

## Rollback

Only if the newer release did not change the database (see CHANGELOG):

```
ls /opt/pagermon/releases/
sudo ln -sfn /opt/pagermon/releases/<older> /opt/pagermon/current
sudo systemctl restart pagermon
```

## Back up

Copy `/var/lib/pagermon` and `/etc/pagermon` (and `/etc/pagermon-reader`).
For a consistent copy while the server runs:

```
sudo -u pagermon python3 -c "import sqlite3; \
  sqlite3.connect('/var/lib/pagermon/pagermon.db').backup( \
  sqlite3.connect('/var/lib/pagermon/backup.db'))"
```

## Import a legacy PagerMon

Before the first start of a new install there is no database, so: install,
stop the service, move the new database away, import, start.

```
sudo systemctl stop pagermon
sudo mv /var/lib/pagermon/pagermon.db /var/lib/pagermon/pagermon.db.new
sudo rm -f /var/lib/pagermon/pagermon.db-wal /var/lib/pagermon/pagermon.db-shm
sudo install -o pagermon -m 0600 messages.db config.json /var/lib/pagermon/
cd /opt/pagermon/current/app
sudo -u pagermon env PAGERMON_DATA_DIR=/var/lib/pagermon ../venv/bin/python manage.py migrate
sudo -u pagermon env PAGERMON_DATA_DIR=/var/lib/pagermon ../venv/bin/python manage.py \
    import_legacy --db /var/lib/pagermon/messages.db --config /var/lib/pagermon/config.json
sudo systemctl start pagermon
```

The imported admins keep their passwords. Delete the copied legacy files
afterwards (the old `config.json` holds plaintext API keys).

## Uninstall

```
sudo systemctl disable --now pagermon pagermon-reader
sudo rm /etc/systemd/system/pagermon.service /etc/systemd/system/pagermon-reader.service
sudo systemctl daemon-reload
sudo rm -rf /opt/pagermon /opt/pagermon-reader
# Data and settings (only if you do not need them):
sudo rm -rf /var/lib/pagermon /var/lib/pagermon-reader /etc/pagermon /etc/pagermon-reader
sudo userdel pagermon; sudo userdel pagermon-reader
```

## Compared with Docker

| | Docker | From source |
|---|---|---|
| OS and Python fixes | weekly image rebuild | `apt upgrade` + restart |
| PagerMon and Python packages | `docker compose pull` | `git checkout` + `install.sh` |
| Hardening | container limits | systemd limits (similar) |
| Rollback | image tag | `current` symlink |
| 32-bit Raspberry Pi | no | no |
