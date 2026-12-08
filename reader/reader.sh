#!/bin/sh
# Decode POCSAG with an RTL-SDR and send pages to PagerMon.
# Change the frequency (-f), squelch (-l) and protocols for your area.
#   rtl_fm     -d device  -E dc: remove DC spike  -l squelch  -s 22050 Hz
#   multimon-ng -a POCSAG512 -a POCSAG1200 -a POCSAG2400 -f alpha -t raw
# Arguments go to pagermon_reader.py; a later --config or --spool-dir
# wins over the default (the systemd unit uses this).
cd "$(dirname "$0")" || exit 1
rtl_fm -E dc -F 0 -l 15 -A fast -f 148.5875M -s22050 - |
  multimon-ng -q -b1 -c -a POCSAG512 -a POCSAG1200 -f alpha -t raw /dev/stdin |
  python3 pagermon_reader.py --config config/config.json "$@"
