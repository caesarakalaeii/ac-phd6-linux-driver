#!/usr/bin/env bash
# Development loop: load the module freshly built in driver/ without installing it.
# Build first as your own user:  make -C driver
# Then:  sudo ./reload.sh [module params, e.g. debug=1]
set -u
KO="$(cd "$(dirname "$0")" && pwd)/driver/HwsAHDCapture.ko"

echo "== unloading old module (if present) =="
# Unbind first: that removes the video and ALSA devices, so PipeWire and OBS let
# go of them. They do that a moment later, so rmmod is retried for 10 seconds.
DRV=/sys/bus/pci/drivers/HwsAHDCapture
for dev in "$DRV"/*:*:*.*; do [ -e "$dev" ] && basename "$dev" > "$DRV/unbind"; done
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -d /sys/module/HwsAHDCapture ] || break; rmmod HwsAHDCapture 2>/dev/null || sleep 1; done
! [ -d /sys/module/HwsAHDCapture ] || { echo "module still in use: close every program that uses the card, then run this script again"; exit 1; }

echo "== loading $KO =="
insmod "$KO" "$@" || { echo "insmod FAILED"; exit 1; }

echo "== oops check =="
if dmesg | tail -200 | grep -q "hws_probe\|BUG: unable to handle"; then
    echo "  !! kernel oops in the driver, see dmesg"
else
    echo "  clean"
fi

echo "== video nodes =="
for d in /dev/video*; do
    printf '%s: %s\n' "$d" "$(v4l2-ctl -d "$d" --info 2>/dev/null | awk -F': ' '/Driver name/{print $2; exit}')"
done
