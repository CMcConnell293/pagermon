#!/bin/sh
# Decode POCSAG with an RTL-SDR and send pages to PagerMon.
# Set the frequency and options for your area. Either edit the defaults
# below, or (systemd install) set them in /etc/pagermon-reader/reader.env:
#   PAGERMON_FREQUENCY   rtl_fm -f value            (default 148.5875M)
#   PAGERMON_RTL_FM_ARGS other rtl_fm options       (default below)
#                        -E dc: remove DC spike, -l squelch, -p ppm, -g gain
#   PAGERMON_PROTOCOLS   multimon-ng decoders       (default below)
# Arguments go to pagermon_reader.py; a later --config or --spool-dir
# wins over the default (the systemd unit uses this).
cd "$(dirname "$0")" || exit 1
FREQUENCY="${PAGERMON_FREQUENCY:-148.5875M}"
RTL_FM_ARGS="${PAGERMON_RTL_FM_ARGS:--E dc -F 0 -l 15 -A fast}"
PROTOCOLS="${PAGERMON_PROTOCOLS:--a POCSAG512 -a POCSAG1200}"
# Word splitting of the *_ARGS values is intended (several options).
# shellcheck disable=SC2086
rtl_fm $RTL_FM_ARGS -f "$FREQUENCY" -s22050 - |
  multimon-ng -q -b1 -c $PROTOCOLS -f alpha -t raw /dev/stdin |
  python3 pagermon_reader.py --config config/config.json "$@"
