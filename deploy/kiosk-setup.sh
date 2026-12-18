#!/bin/sh
# Start the kiosk (deploy/opentorch-kiosk) when the desktop user logs in on the touchscreen.
#
#   sudo /opt/opentorch/deploy/kiosk-setup.sh <desktop user>
#
# The desktop must log in by itself (raspi-config: System Options > Boot / Auto Login >
# Desktop Autologin). Raspberry Pi OS runs the labwc compositor; a user's own
# ~/.config/labwc/autostart is used in place of the system one, so the taskbar and the desktop
# do not start: only the kiosk. An old autostart file is kept as autostart.before-opentorch.
set -eu
user=${1:?"give the desktop user, e.g. sudo $0 oven"}
home=$(getent passwd "$user" | cut -d: -f6)
[ -n "$home" ] || { echo "no user $user" >&2; exit 1; }
command -v chromium >/dev/null || { echo "chromium is not installed: sudo apt install chromium" >&2; exit 1; }

dir="$home/.config/labwc"
install -d -o "$user" -g "$user" "$home/.config" "$dir"
if [ -e "$dir/autostart" ] && ! grep -q opentorch-kiosk "$dir/autostart"; then
    cp -p "$dir/autostart" "$dir/autostart.before-opentorch"
fi
printf '/opt/opentorch/deploy/opentorch-kiosk &\n' > "$dir/autostart"
chown "$user:$user" "$dir/autostart"
echo "Kiosk set for $user. Reboot to start it."
