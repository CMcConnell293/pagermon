#!/bin/sh
# PagerMon container entry point.
#   serve (default)  migrate, create the first admin if needed, start gunicorn
#   manage ARGS      python manage.py ARGS (e.g. import_legacy, create_apikey)
#   anything else    run as given
set -eu

APP_UID=1000
APP_GID=1000

as_app() {
  if [ "$(id -u)" = "0" ]; then
    exec setpriv --reuid="$APP_UID" --regid="$APP_GID" --clear-groups "$@"
  fi
  exec "$@"
}

if [ "$(id -u)" = "0" ] && [ "$(stat -c %u /data)" != "$APP_UID" ]; then
  # First start: Docker makes a host bind mount owned by root. Give it,
  # and anything copied into it (e.g. a legacy database), to the app user.
  # Later starts skip this: the app makes /data mode 0700, and root here
  # has no DAC_OVERRIDE (compose drops it), so it cannot read /data.
  find /data -xdev ! -user "$APP_UID" -exec chown "$APP_UID:$APP_GID" {} + ||
    echo "PagerMon: could not give all of /data to uid $APP_UID." \
         "On the host, run: chown -R $APP_UID:$APP_GID <data folder>" >&2
fi

case "${1:-serve}" in
  serve)
    shift || true
    # Each step runs as the app user.
    setpriv_cmd=""
    if [ "$(id -u)" = "0" ]; then
      setpriv_cmd="setpriv --reuid=$APP_UID --regid=$APP_GID --clear-groups"
    fi
    $setpriv_cmd python manage.py migrate --noinput -v0
    $setpriv_cmd python manage.py ensure_admin
    as_app gunicorn --config /app/gunicorn.conf.py pagermon.wsgi "$@"
    ;;
  manage)
    shift
    as_app python manage.py "$@"
    ;;
  *)
    as_app "$@"
    ;;
esac
