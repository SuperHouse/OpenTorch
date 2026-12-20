#!/bin/sh
# Start the kiosk (deploy/opentorch-kiosk) when the desktop user logs in on the touchscreen.
#
#   sudo /opt/opentorch/deploy/kiosk-setup.sh <desktop user> [scale]
#
# scale: Chromium's scale, so that the screen shows 1280 x 800 CSS px. Default 1.5 for the
# oven's 1920 x 1200 screen; 1 for a 1280 x 800 screen (e.g. the EDATEC CM4 test panel).
#
# The desktop must log in by itself (raspi-config: System Options > Boot / Auto Login >
# Desktop Autologin). Raspberry Pi OS runs the labwc compositor; a user's own
# ~/.config/labwc/autostart is used in place of the system one, so the taskbar and the desktop
# do not start: only the kiosk. An old autostart file is kept as autostart.before-opentorch.
set -eu
user=${1:?"give the desktop user, e.g. sudo $0 oven"}
scale=${2:-1.5}
case "$scale" in *[!0-9.]*|"") echo "scale must be a number, e.g. 1 or 1.5" >&2; exit 2 ;; esac
home=$(getent passwd "$user" | cut -d: -f6)
[ -n "$home" ] || { echo "no user $user" >&2; exit 1; }
# Some Raspberry Pi OS images come without Chromium (seen on Trixie with desktop, 2026-12-21).
if ! command -v chromium >/dev/null; then
    echo "Installing Chromium"
    apt-get update -q && apt-get install -y -q chromium
fi

dir="$home/.config/labwc"
install -d -o "$user" -g "$user" "$home/.config" "$dir"
if [ -e "$dir/autostart" ] && ! grep -q opentorch-kiosk "$dir/autostart"; then
    cp -p "$dir/autostart" "$dir/autostart.before-opentorch"
fi
printf 'OPENTORCH_KIOSK_SCALE=%s /opt/opentorch/deploy/opentorch-kiosk &\n' "$scale" > "$dir/autostart"
chown "$user:$user" "$dir/autostart"
echo "Kiosk set for $user, scale $scale. Reboot to start it."
