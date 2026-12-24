#!/bin/sh
# Decode POCSAG with an RTL-SDR and send pages to PagerMon.
# Set the frequency and options for your area. Either edit the defaults
# below, or (systemd install) set them in /etc/pagermon-reader/reader.env:
#   PAGERMON_FREQUENCY   rtl_fm -f value            (default 148.5875M)
#   PAGERMON_RTL_FM_ARGS other rtl_fm options       (default below)
#                        -E dc: remove DC spike, -l squelch, -p ppm, -g gain
#   PAGERMON_PROTOCOLS   multimon-ng decoders       (default below)
#   PAGERMON_LOWPASS     low-pass filter in Hz, needs sox (default: off)
#                        300 for POCSAG512; removes noise spikes that cause
#                        bit errors (see README.md, "Missed pages")
#   PAGERMON_LIMIT       with PAGERMON_LOWPASS: gain in dB before the filter,
#                        so that sox clips the spikes (default: off; try 20)
# Arguments go to pagermon_reader.py; a later --config or --spool-dir
# wins over the default (the systemd unit uses this).
cd "$(dirname "$0")" || exit 1
FREQUENCY="${PAGERMON_FREQUENCY:-148.5875M}"
RTL_FM_ARGS="${PAGERMON_RTL_FM_ARGS:--E dc -F 0 -l 15 -A fast}"
PROTOCOLS="${PAGERMON_PROTOCOLS:--a POCSAG512 -a POCSAG1200}"
LOWPASS="${PAGERMON_LOWPASS:-}"
LIMIT="${PAGERMON_LIMIT:-}"

die() { echo "reader.sh: $*" >&2; exit 1; }

# Word splitting of $RTL_FM_ARGS and $PROTOCOLS is intended (several options).
receive() {
  # shellcheck disable=SC2086
  rtl_fm $RTL_FM_ARGS -f "$FREQUENCY" -s22050 -
}
# --buffer: small blocks, so a page is not held back. -D: no dither noise.
# -V0: no clipping warning (clipping is what PAGERMON_LIMIT is for).
lowpass() {
  sox -q -D -V0 --buffer 1024 -t raw -r 22050 -e signed -b 16 -c 1 - \
    -t raw - ${LIMIT:+gain "$LIMIT"} lowpass "$LOWPASS"
}
decode() {
  # shellcheck disable=SC2086
  multimon-ng -q -b1 -c $PROTOCOLS -f alpha -t raw /dev/stdin |
    python3 pagermon_reader.py --config config/config.json "$@"
}

case "$LIMIT" in
  "") ;;
  [1-9]|[1-5][0-9]) [ -n "$LOWPASS" ] || die "PAGERMON_LIMIT needs PAGERMON_LOWPASS" ;;
  *) die "PAGERMON_LIMIT: not a whole number from 1 to 59 (dB)" ;;
esac

if [ -z "$LOWPASS" ]; then
  receive | decode "$@"
else
  case "$LOWPASS" in
    *[!0-9]*|0*|??????*) die "PAGERMON_LOWPASS: not a frequency in Hz" ;;
  esac
  # The filter must be below half of the 22050 Hz sample rate.
  [ "$LOWPASS" -lt 11025 ] || die "PAGERMON_LOWPASS must be below 11025"
  command -v sox >/dev/null || die "PAGERMON_LOWPASS needs sox (apt install sox)"
  receive | lowpass | decode "$@"
fi
