#!/bin/bash
# Mac-side Phase 0 probe. All output is also appended to mac-probe.log next to this script.
#   ./mac-probe.sh info                               system, displays, DDC display list, USB, power settings (read-only)
#   ./mac-probe.sh ddc-get                            current input (VCP 0x60) of every DDC display (read-only)
#   ./mac-probe.sh ddc-roundtrip <n> <to> <back> [s]  m1ddc display <n>: set input <to>, wait s (default 10),
#                                                     read from inactive input, set <back>, poll until it returns
#   ./mac-probe.sh disable <displayID> [s]            software-disable a display for s seconds, then restore
#   ./mac-probe.sh usb                                is Wooting / Scarlett / UGREEN hub visible on this Mac?
# Input codes (decimal, as m1ddc wants them): DP=15, HDMI-1=17, ASUS USB-C=26

set -u
DIR="$(cd "$(dirname "$0")" && pwd)"
LOG="$DIR/mac-probe.log"
echo "mac-probe: starting '${1:-info}' (log: $LOG)"

need_m1ddc() {
  command -v m1ddc >/dev/null || { echo "m1ddc not found: brew install m1ddc"; exit 1; }
}

ddc_input() { m1ddc display "$1" get input 2>&1; }

usb_check() {
  echo "--- USB devices of interest"
  # newer macOS: SPUSBDataType is empty, devices are under SPUSBHostDataType / IOUSBHostDevice
  { system_profiler SPUSBHostDataType SPUSBDataType 2>/dev/null
    ioreg -r -c IOUSBHostDevice -l -w0 2>/dev/null | grep -E '"(USB Product Name|kUSBProductString)"'
  } | egrep -i 'wooting|scarlett|focusrite|logitech|ugreen|hub|webcam|receiver' | sed 's/^ */  /' | sort -u || true
}

{
echo "===== $(date '+%F %T')  $*"
case "${1:-info}" in
info)
  echo "--- system";   sw_vers; uname -m
  echo "--- CoreGraphics displays (first run compiles, may take ~30s)"
  if xcode-select -p >/dev/null 2>&1; then swift "$DIR/displays.swift" list; else echo "SKIPPED: no developer tools (run: xcode-select --install)"; fi
  echo "--- system_profiler"; system_profiler SPDisplaysDataType | sed -n '/Displays:/,$p'
  if command -v m1ddc >/dev/null; then echo "--- m1ddc"; m1ddc display list; else echo "--- m1ddc not installed (brew install m1ddc)"; fi
  usb_check
  echo "--- power"; pmset -g | egrep -i 'sleep|womp|tcpkeepalive|powernap|standby'
  echo "--- sleep assertions"; pmset -g assertions | egrep -i 'PreventSystemSleep|PreventUserIdleSystemSleep|ClamshellSleep' | head -20
  ;;
ddc-get)
  need_m1ddc
  m1ddc display list | awk -F'[][]' '/^\[/{print $2}' | while read -r n; do echo "display $n input: $(ddc_input "$n")"; done
  ;;
ddc-roundtrip)
  need_m1ddc
  n=$2; to=$3; back=$4; secs=${5:-10}
  echo "before: $(ddc_input "$n")"
  m1ddc display "$n" set input "$to"; echo "set input $to -> exit $?"
  sleep "$secs"
  echo "after ${secs}s (from inactive input): $(ddc_input "$n")"
  m1ddc display "$n" set input "$back"; echo "set input $back -> exit $?"
  for i in $(seq 1 15); do
    sleep 1; cur=$(ddc_input "$n"); echo "  +${i}s: $cur"
    [ "$cur" = "$back" ] && break
  done
  ;;
disable)
  swift "$DIR/displays.swift" disable "$2" "${3:-10}"
  ;;
usb)
  usb_check
  ;;
*)
  sed -n '2,10p' "$0"
  ;;
esac
} 2>&1 | tee -a "$LOG"
