# PagerMon reader

Reads `multimon-ng` output and sends each page to the PagerMon server.
Python 3 standard library only (Debian: `apt install python3`).

## Set up

1. On the server: `python manage.py create_apikey rx1` (an `ingest` key),
   or add a key on the Settings page.
2. `cp config/config.example.json config/config.json` and set
   `hostname`, `apikey` and `identifier`.
3. Edit the frequency in `reader.sh` (or set `PAGERMON_FREQUENCY`), then
   run `./reader.sh`.

`config.json` uses the keys of the legacy `client/config/config.json`, so
an old file works. `EAS` settings are ignored (EAS decoding was removed).

## Run as a service (systemd, Debian)

`pagermon-reader.service` runs `reader.sh` as its own user, restarts it
when it stops (also when the dongle is unplugged), and limits it to the
network, USB devices and its spool folder.

On the server machine, `sudo ./install.sh --with-reader` does all of the
steps below (see `docs/SOURCE.md`). On another machine (for example a Pi
next to the aerial), do them by hand:

```
sudo apt install rtl-sdr multimon-ng python3 sox
sudo useradd --system --user-group --no-create-home --home-dir /nonexistent \
    --shell /usr/sbin/nologin pagermon-reader

# Program (root-owned, read-only for the service).
sudo install -d -m 0755 /opt/pagermon-reader
sudo install -m 0644 pagermon_reader.py /opt/pagermon-reader/
sudo install -m 0755 reader.sh /opt/pagermon-reader/

# Config (holds the API key: readable by the service group only)
sudo install -d -m 0750 -g pagermon-reader /etc/pagermon-reader
sudo install -m 0640 -g pagermon-reader config/config.example.json \
    /etc/pagermon-reader/config.json
sudoedit /etc/pagermon-reader/config.json

# Radio settings: frequency, rtl_fm options, decoders, filter (see reader.sh)
echo 'PAGERMON_FREQUENCY=148.5875M' | sudo tee /etc/pagermon-reader/reader.env

sudo install -m 0644 pagermon-reader.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pagermon-reader
journalctl -u pagermon-reader -f
```

The spool is `/var/lib/pagermon-reader/spool` (systemd makes it). To keep
pages from an earlier run, move the old `spool/` folder there and run
`sudo chown -R pagermon-reader: /var/lib/pagermon-reader`.

Check before the first start:

- The DVB TV driver must not hold the dongle. Debian's `rtl-sdr` package
  blocks it in `/etc/modprobe.d/`; if `lsmod | grep dvb_usb_rtl28xxu`
  shows it, unplug and plug in the dongle (or reboot).
- `ls -l /dev/bus/usb/*/*` shows the dongle in group `plugdev`. The
  service user gets that group.

Errors in the journal: `usb_open error -3` is a permission problem
(group). `usb_claim_interface error -6` is the DVB driver.

## Missed pages

If the signal is there but pages are missed, set these in
`/etc/pagermon-reader/reader.env`, then
`sudo systemctl restart pagermon-reader`:

```
PAGERMON_RTL_FM_ARGS=-g 20 -E dc -F 0 -l 0 -A fast
PAGERMON_PROTOCOLS=-b2 -p -a POCSAG512
PAGERMON_LOWPASS=300
PAGERMON_LIMIT=20
```

With `-p`, also set `"dropGarbled": true` in `config.json`.

- **`PAGERMON_LOWPASS`** (Hz, needs `sox`) filters the audio before
  `multimon-ng`. Noise spikes cause more bit errors than `-b1` can
  correct, and the page is dropped with no message. Two recordings
  (POCSAG512, NESDR SMArt v5) had 5 and 10 pages. Decoded: 0 and 0 without
  the filter, 5 and 7 with 600, 5 and 10 with 300. 300 is for 512 baud.
  For 1200 baud try a higher value, for example 700 (not tested).
  Not set: no filter.
- **`PAGERMON_LIMIT`** (dB, only with `PAGERMON_LOWPASS`) amplifies the
  audio before the filter, so that the spikes are clipped. It made 2 of 3
  weak pages readable that the filter alone lost, and lost none in four
  other recordings. Not set: off.
- **`-b2`** in `PAGERMON_PROTOCOLS` corrects 2 bit errors in each code
  word. It replaces the built-in `-b1` (the last `-b` wins). It decoded a
  weak page that `-b1` lost.
- **`-p`** also prints pages that do not end cleanly. When a transmitter
  stops directly after a full-length page (160 characters), `multimon-ng`
  reads noise as the end and drops the complete page. This can happen to
  the last page of each transmission. Side effects: a page can have wrong
  characters at the end, or be cut short, and noise can look like a page
  with a false capcode.
- **`dropGarbled`** (`config.json`, default false) skips that noise: text
  with fewer than 4 readable characters, more than 15 % unreadable
  characters, only a cut time stamp, or a short piece that is damaged in
  the middle. A page that is cut short but readable is still sent.
- Two transmitters on one frequency, received at similar strength, also
  cause such spikes. More gain does not help then; the filter does.
- **`-g`** sets a fixed gain. Without it, `rtl_fm` uses automatic gain.
  Too much gain overloads the dongle. Try some values between 12 and 40.
- **`-l 0`** turns the squelch off, so it cannot cut a weak page.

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
