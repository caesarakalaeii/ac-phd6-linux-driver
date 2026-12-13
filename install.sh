#!/usr/bin/env bash
# Install the patched HWS capture driver through DKMS (rebuilds on kernel
# updates, loads at boot) and remove the stale vendor install it replaces.
#
#   sudo ./install.sh [module params, e.g. debug=1]
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
NAME=hws-8582
VER=$(sed -n 's/^PACKAGE_VERSION="\(.*\)"/\1/p' "$HERE/driver/dkms.conf")

# The vendor's own installer leaves these behind. They are for other card models,
# fail to build on current kernels, and can keep this module from loading.
echo "== removing any old vendor install =="
for old in HwsAHDCapture/1.0.0.230324 HwsCapture.ko/1.0.0.230324 "$NAME/$VER"; do
    dkms remove "$old" --all >/dev/null 2>&1 || true
done
rm -rf /var/lib/dkms/HwsAHDCapture /var/lib/dkms/HwsCapture.ko \
    /usr/src/HwsAHDCapture-1.0.0.230324 /usr/src/HwsCapture.ko-1.0.0.230324 \
    /usr/local/share/HWS /usr/bin/hws-repair.sh /usr/bin/hws-uninstall.sh \
    "/usr/src/$NAME-$VER" \
    /etc/modules-load.d/hwscapture.conf /etc/modprobe.d/blacklist-hwsuhdx1.conf

echo "== installing $NAME $VER for every installed kernel =="
install -d "/usr/src/$NAME-$VER"
install -m644 "$HERE"/driver/{Makefile,dkms.conf,hws.h,hws_reg.h,hws_video.c} "/usr/src/$NAME-$VER/"
for build in /usr/lib/modules/*/build; do
    dkms install "$NAME/$VER" -k "$(basename "$(dirname "$build")")"
done

echo "== loading the installed module =="
# Unbind first: that removes the video and ALSA devices, so PipeWire and OBS let
# go of them. They do that a moment later, so rmmod is retried for 10 seconds.
DRV=/sys/bus/pci/drivers/HwsAHDCapture
for dev in "$DRV"/*:*:*.*; do [ -e "$dev" ] && basename "$dev" > "$DRV/unbind"; done
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -d /sys/module/HwsAHDCapture ] || break; rmmod HwsAHDCapture 2>/dev/null || sleep 1; done
! [ -d /sys/module/HwsAHDCapture ] || { echo "module still in use: close every program that uses the card, then run this script again"; exit 1; }
modprobe HwsAHDCapture "$@"
dkms status "$NAME"
modinfo -F filename HwsAHDCapture
