#!/bin/sh
# PagerMon installer: install or upgrade from this checkout.
#
#   sudo ./install.sh                 server only
#   sudo ./install.sh --with-reader   server + reader (rtl-sdr, multimon-ng, sox)
#
# Needs Debian 13 (trixie) on amd64 or arm64, with systemd. This includes
# 64-bit Raspberry Pi OS. To upgrade: git pull (or git checkout vX.Y.Z),
# then run this script again. See docs/SOURCE.md.
set -eu

PREFIX=/opt/pagermon
ETC=/etc/pagermon
DATA=/var/lib/pagermon
UNIT_DIR=/etc/systemd/system
READER_DIR=/opt/pagermon-reader
READER_ETC=/etc/pagermon-reader
KEEP_RELEASES=2

say() { printf '==> %s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }

usage() {
  sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
}

WITH_READER=0
for arg in "$@"; do
  case "$arg" in
    --with-reader) WITH_READER=1 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "unknown option: $arg" ;;
  esac
done

SRC=$(cd "$(dirname "$0")" && pwd)

# ---------------------------------------------------------------- checks
[ "$(id -u)" = 0 ] || die "run as root: sudo $0"
[ -f "$SRC/server/manage.py" ] && [ -f "$SRC/server/requirements.txt" ] ||
  die "run this script from a PagerMon checkout"
[ -d /run/systemd/system ] || die "systemd is not running"
# shellcheck source=/dev/null
. /etc/os-release
[ "${VERSION_CODENAME:-}" = trixie ] ||
  die "needs Debian 13 (trixie); this is ${PRETTY_NAME:-unknown}"
ARCH=$(dpkg --print-architecture)
case "$ARCH" in
  amd64|arm64) ;;
  *) die "needs amd64 or arm64; this is $ARCH. On a Raspberry Pi, use the" \
         "64-bit Raspberry Pi OS (bcrypt has no 32-bit ARM wheel)." ;;
esac

# ---------------------------------------------------------- OS packages
say "Debian packages"
export DEBIAN_FRONTEND=noninteractive
PKGS="python3 python3-venv ca-certificates"
[ "$WITH_READER" = 1 ] && PKGS="$PKGS rtl-sdr multimon-ng sox"
apt-get update -q
# shellcheck disable=SC2086
apt-get install -y -q --no-install-recommends $PKGS

# ----------------------------------------------------------------- users
if ! getent group pagermon >/dev/null; then
  groupadd --system pagermon
fi
if ! id pagermon >/dev/null 2>&1; then
  useradd --system --gid pagermon --home-dir /nonexistent --no-create-home \
          --shell /usr/sbin/nologin pagermon
fi

# --------------------------------------------- new release (code + venv)
STAMP=$(date +%Y%m%d%H%M%S)
REL="$PREFIX/releases/$STAMP"
[ -e "$REL" ] && die "$REL exists; wait one second and run again"
say "New release: $REL"
install -d -m 0755 "$PREFIX" "$PREFIX/releases" "$REL" "$REL/app"
# Copy the server code. Never copy a local data folder, venv or build output.
tar -C "$SRC/server" \
    --exclude=./data --exclude=./.venv --exclude=./staticfiles \
    --exclude=__pycache__ --exclude='*.pyc' --exclude='*.db' \
    -cf - . | tar -C "$REL/app" --no-same-owner -xf -
VERSION=$(git -c safe.directory="$SRC" -C "$SRC" describe --tags --always --dirty 2>/dev/null ||
          echo unknown)
printf '%s\n' "$VERSION" > "$REL/VERSION"

say "Python packages (hash-checked wheels only)"
python3 -m venv "$REL/venv"
"$REL/venv/bin/pip" install --quiet --disable-pip-version-check --no-input \
    --no-cache-dir --require-hashes --only-binary=:all: \
    -r "$REL/app/requirements.txt"

say "Static files"
BUILD_DATA=$(mktemp -d)
(cd "$REL/app" &&
  PAGERMON_DATA_DIR="$BUILD_DATA" PAGERMON_SECRET_KEY=build-only \
  PAGERMON_STATIC_MANIFEST=1 \
  "$REL/venv/bin/python" manage.py collectstatic --noinput -v 0)
rm -rf "$BUILD_DATA"
"$REL/venv/bin/python" -m compileall -q "$REL/app" >/dev/null
chown -R root:root "$REL"
chmod -R u=rwX,go=rX "$REL"

# --------------------------------------------------------------- config
install -d -m 0750 -o root -g pagermon "$ETC"
if [ ! -e "$ETC/pagermon.env" ]; then
  TZ_NAME=$(timedatectl show -p Timezone --value 2>/dev/null || true)
  if [ -z "$TZ_NAME" ] && [ -L /etc/localtime ]; then
    TZ_NAME=$(readlink /etc/localtime | sed 's|.*/zoneinfo/||')
  fi
  say "New settings file: $ETC/pagermon.env (TZ=${TZ_NAME:-UTC})"
  umask 027
  cat > "$ETC/pagermon.env" <<EOF
# PagerMon settings. After a change: sudo systemctl restart pagermon
# All variables: docs/DOCKER.md, section "Environment".
TZ=${TZ_NAME:-UTC}
PAGERMON_PORT=8000
#PAGERMON_ALLOWED_HOSTS=pagermon.lan
#PAGERMON_HTTPS=1
#PAGERMON_CSRF_TRUSTED_ORIGINS=https://pager.example.org
#PAGERMON_WORKERS=2
# First admin only (else a random password, shown once in the journal):
#PAGERMON_ADMIN_USER=admin
#PAGERMON_ADMIN_PASSWORD=
EOF
  umask 022
  chown root:pagermon "$ETC/pagermon.env"
  chmod 0640 "$ETC/pagermon.env"
fi
PORT=$(sed -n 's/^PAGERMON_PORT=\([0-9][0-9]*\)$/\1/p' "$ETC/pagermon.env" |
       tail -n 1)
PORT=${PORT:-8000}

# ------------------------------------------------- switch and (re)start
FIRST_START=0
[ -e "$PREFIX/current" ] || FIRST_START=1
ln -sfn "$REL" "$PREFIX/current.new"
mv -T "$PREFIX/current.new" "$PREFIX/current"
install -m 0644 "$REL/app/pagermon.service" "$UNIT_DIR/pagermon.service"
systemctl daemon-reload
systemctl enable --quiet pagermon
say "Starting the server (migrations run first)"
START_TIME=$(date '+%Y-%m-%d %H:%M:%S')
systemctl restart pagermon

i=0
until "$REL/venv/bin/python" -c "import sys, urllib.request
sys.exit(0 if urllib.request.urlopen(
    'http://127.0.0.1:$PORT/healthz', timeout=2).read() == b'ok' else 1)" \
    2>/dev/null; do
  i=$((i + 1))
  if [ "$i" -ge 60 ]; then
    journalctl -u pagermon --since "$START_TIME" --no-pager | tail -n 40 >&2
    die "the server did not answer on port $PORT. Log above."
  fi
  sleep 1
done
say "Server OK: http://$(hostname -f 2>/dev/null || hostname):$PORT/ ($VERSION)"

# Keep the newest $KEEP_RELEASES releases (for a rollback).
# shellcheck disable=SC2012
ls -1d "$PREFIX"/releases/*/ 2>/dev/null | sort -r |
  tail -n +$((KEEP_RELEASES + 1)) | while read -r old; do
    rm -rf "$old"
  done

# ---------------------------------------------------------------- reader
if [ "$WITH_READER" = 1 ]; then
  say "Reader"
  getent group plugdev >/dev/null || groupadd --system plugdev
  if ! id pagermon-reader >/dev/null 2>&1; then
    useradd --system --user-group --groups plugdev --home-dir /nonexistent \
            --no-create-home --shell /usr/sbin/nologin pagermon-reader
  fi
  install -d -m 0755 "$READER_DIR"
  install -m 0644 "$SRC/reader/pagermon_reader.py" "$READER_DIR/"
  install -m 0755 "$SRC/reader/reader.sh" "$READER_DIR/"
  install -d -m 0750 -o root -g pagermon-reader "$READER_ETC"
  if [ ! -e "$READER_ETC/config.json" ]; then
    say "New reader config with a new ingest API key"
    KEY=$(cd "$PREFIX/current/app" &&
          runuser -u pagermon -- env PAGERMON_DATA_DIR="$DATA" \
            "$PREFIX/current/venv/bin/python" manage.py create_apikey \
            "reader-$(hostname -s)" --scope ingest)
    umask 027
    KEY="$KEY" PORT="$PORT" IDENT="$(hostname -s)" python3 - \
        "$READER_ETC/config.json" <<'EOF'
import json, os, sys
config = {'hostname': 'http://127.0.0.1:%s' % os.environ['PORT'],
          'apikey': os.environ['KEY'],
          'identifier': os.environ['IDENT'],
          'sendFunctionCode': False,
          'useTimestamp': True,
          'dropGarbled': False}
with open(sys.argv[1], 'w') as f:
    json.dump(config, f, indent=2)
    f.write('\n')
EOF
    umask 022
    unset KEY
    chown root:pagermon-reader "$READER_ETC/config.json"
    chmod 0640 "$READER_ETC/config.json"
  fi
  if [ ! -e "$READER_ETC/reader.env" ]; then
    cat > "$READER_ETC/reader.env" <<'EOF'
# PagerMon reader radio settings (see /opt/pagermon-reader/reader.sh).
# After a change: sudo systemctl restart pagermon-reader
#PAGERMON_FREQUENCY=148.5875M
#PAGERMON_RTL_FM_ARGS=-E dc -F 0 -l 15 -A fast
#PAGERMON_PROTOCOLS=-a POCSAG512 -a POCSAG1200
# Low-pass filter in Hz (off if not set). Try 300 if POCSAG512 pages are missed.
#PAGERMON_LOWPASS=300
# Limiter in dB, with PAGERMON_LOWPASS (off if not set). Try 20.
#PAGERMON_LIMIT=20
EOF
    chown root:pagermon-reader "$READER_ETC/reader.env"
    chmod 0640 "$READER_ETC/reader.env"
  fi
  install -m 0644 "$SRC/reader/pagermon-reader.service" \
    "$UNIT_DIR/pagermon-reader.service"
  systemctl daemon-reload
  systemctl enable --quiet pagermon-reader
  if systemctl is-active --quiet pagermon-reader; then
    systemctl restart pagermon-reader
    say "Reader restarted"
  else
    say "Reader installed, not started. Next:"
    echo "    1. Set PAGERMON_FREQUENCY in $READER_ETC/reader.env"
    echo "    2. Plug in the SDR; check it with: rtl_test -t"
    echo "    3. sudo systemctl start pagermon-reader"
    echo "       journalctl -u pagermon-reader -f"
  fi
fi

# ------------------------------------------------------------------ done
if [ "$FIRST_START" = 1 ]; then
  say "First admin (shown once; change the password after you sign in):"
  journalctl -u pagermon --since "$START_TIME" --no-pager -o cat |
    sed -n '/created the first admin/,/^=*$/p' | sed 's/^/    /'
fi
say "Done. Settings: $ETC/pagermon.env  Data: $DATA  Log: journalctl -u pagermon"
