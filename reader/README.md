# PagerMon reader

Reads `multimon-ng` output and sends each page to the PagerMon server.
Python 3 standard library only (Debian: `apt install python3`).

## Set up

1. On the server: `python manage.py create_apikey rx1` (an `ingest` key),
   or add a key on the Settings page.
2. `cp config/config.example.json config/config.json` and set
   `hostname`, `apikey` and `identifier`.
3. Edit the frequency in `reader.sh`, then run `./reader.sh`.

`config.json` uses the keys of the legacy `client/config/config.json`, so
an old file works. `EAS` settings are ignored (EAS decoding was removed).

## Spool

Each page is written to `spool/` (next to this script) before it is
sent, and removed when the server accepts it. If the server is down,
pages wait there and are sent in order when it is back, also after a
reader restart. Pages the server rejects for good (bad key, bad data)
move to `spool/failed/`. Change the folder with `--spool-dir`.

## Changes from legacy reader.js

- Pages are kept on disk until sent (legacy kept 10 retries in memory).
- `useTimestamp: false` now works (legacy always used time stamps).
- A line it cannot parse is skipped (legacy could crash).
- EAS (US/Canada weather alerts) is removed.

## Tests

`python3 -m unittest discover -s reader/tests -t reader` (from the repo
root). `tests/data/legacy_golden.json` holds what legacy `reader.js`
posted for `tests/data/multimon_sample.txt`; the parser must match it.
