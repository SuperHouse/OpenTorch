#!/bin/sh
# Install or update OpenTorch on the Raspberry Pi at the oven (deploy/README.md).
#
#   sudo /opt/opentorch/deploy/install.sh [--test-device] [--simulated]
#
#   --test-device  a test computer, not the one at the oven: the data may be on the root
#                  filesystem (no data SSD), and a new ui.env has uploads to Register off.
#   --simulated    opentorchd runs the simulated oven, not the serial port. Its sessions are
#                  never uploaded to Register. Without this option, an earlier --simulated is
#                  undone.
#
# Run it from the git clone at /opt/opentorch, with the overlay (read-only root) off. It can be
# run again after each `git pull`: it keeps the configuration files and the data, and it
# refuses to restart opentorchd while the oven is heating or cooling down.
set -eu

OPT=/opt/opentorch
DATA=/var/lib/opentorch
UNITS="opentorchd.service opentorch-ui.service opentorch-sync.service opentorch-sync.timer opentorch-upload.service opentorch-upload.timer"

TEST_DEVICE=no
SIMULATED=no
for arg in "$@"; do
    case "$arg" in
        --test-device) TEST_DEVICE=yes ;;
        --simulated) SIMULATED=yes ;;
        *) echo "install.sh: unknown option $arg" >&2; exit 2 ;;
    esac
done

say() { printf '\n== %s\n' "$*"; }
die() { printf '\ninstall.sh: %s\n' "$*" >&2; exit 1; }

# ---- Checks -------------------------------------------------------------------------------
[ "$(id -u)" -eq 0 ] || die "run it with sudo"
here=$(cd "$(dirname "$0")/.." && pwd)
[ "$here" = "$OPT" ] || die "the clone must be at $OPT (it is at $here): the units use that path"
if [ "$(findmnt -n -o FSTYPE /)" = "overlay" ]; then
    die "the overlay (read-only root) is on, so the install would be lost at the next boot. Turn it off first (deploy/README.md, \"Update\")"
fi
if [ "$TEST_DEVICE" = no ]; then
    mountpoint -q "$DATA" 2>/dev/null ||
        die "$DATA is not mounted. Mount the data SSD first (deploy/README.md, \"2. Data SSD\")"
fi
# Also on a test device: an fstab entry for the data disk that is not mounted. The units need
# that mount (RequiresMountsFor), so they would fail, and the install would write a new ui.env
# under the mount point, hidden when the disk comes back (2026-12-27: a failed memory stick).
if findmnt --fstab -n --mountpoint "$DATA" >/dev/null 2>&1 && ! mountpoint -q "$DATA"; then
    die "/etc/fstab has an entry for $DATA, but nothing is mounted there. Connect the data disk, or remove its line from /etc/fstab (deploy/README.md, \"2. Data SSD\")"
fi

# A restart of opentorchd sends heat-off. Never do that during a session or its cool-down.
if systemctl is-active --quiet opentorchd.service; then
    state=$("$OPT/controller/.venv/bin/python" -c "
import sys; sys.path.insert(0, '$OPT/controller')
from oven.client import Client
with Client(timeout=10) as c:
    print(c.status()['state'])
" 2>/dev/null || echo UNKNOWN)
    case "$state" in
        OFF|IDLE|FAULT) ;;
        *) die "the oven is $state. Wait until it is IDLE or OFF, then run this again" ;;
    esac
fi

# ---- Packages -----------------------------------------------------------------------------
say "Packages"
apt-get update -q
apt-get install -y -q python3-venv python3-pip git curl

# ---- Users and groups ---------------------------------------------------------------------
# opentorchd: the supervisor, the only user in dialout. opentorch-ui: the UI and its timers.
# Group opentorch: may use the supervisor's socket and read the session logs.
say "Users"
getent group opentorch >/dev/null || groupadd --system opentorch
if ! id opentorchd >/dev/null 2>&1; then
    useradd --system --user-group --groups opentorch,dialout \
        --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin opentorchd
fi
if ! id opentorch-ui >/dev/null 2>&1; then
    useradd --system --user-group --groups opentorch \
        --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin opentorch-ui
fi
# The person who installs may use ovenctl.py (it needs the socket). Takes effect at next login.
if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then
    usermod -aG opentorch "$SUDO_USER"
fi

# The oven's serial adapter belongs to dialout (some images give FTDI devices to plugdev).
install -m 0644 "$OPT/deploy/udev/70-opentorch-serial.rules" /etc/udev/rules.d/70-opentorch-serial.rules
udevadm control --reload
udevadm trigger --subsystem-match=tty --action=add
udevadm settle || true

# Session data reaches the data disk within about 5 s (a power cut loses less).
install -m 0644 "$OPT/deploy/sysctl/90-opentorch-writeback.conf" /etc/sysctl.d/90-opentorch-writeback.conf
sysctl -q -p /etc/sysctl.d/90-opentorch-writeback.conf

# ---- Data ---------------------------------------------------------------------------------
say "Data in $DATA"
install -d -o root -g opentorch -m 0750 "$DATA"
install -d -o opentorchd -g opentorch -m 2750 "$DATA/logs"
install -d -o opentorch-ui -g opentorch-ui -m 0750 "$DATA/ui"
if [ ! -e "$DATA/opentorchd.toml" ]; then
    install -o root -g opentorch -m 0640 "$OPT/deploy/opentorchd.toml.template" "$DATA/opentorchd.toml"
    echo "made $DATA/opentorchd.toml: check the port in it"
fi
if [ ! -e "$DATA/ui.env" ]; then
    key=$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')
    host=$(hostname)
    uploads=on
    [ "$TEST_DEVICE" = yes ] && uploads=off
    sed -e "s|@SECRET_KEY@|$key|" -e "s|@HOSTNAME@|$host|g" -e "s|@UPLOADS@|$uploads|" \
        "$OPT/deploy/ui.env.template" > "$DATA/ui.env.new"
    chown root:opentorch-ui "$DATA/ui.env.new"
    chmod 0640 "$DATA/ui.env.new"
    mv "$DATA/ui.env.new" "$DATA/ui.env"
    echo "made $DATA/ui.env: set REGISTER_API_URL and REGISTER_API_KEY in it"
fi

# ---- Python -------------------------------------------------------------------------------
# The venvs belong to this computer (never copied from a Mac).
say "Python environments"
[ -x "$OPT/controller/.venv/bin/python" ] || python3 -m venv "$OPT/controller/.venv"
"$OPT/controller/.venv/bin/pip" install -q --upgrade pip
"$OPT/controller/.venv/bin/pip" install --progress-bar off -r "$OPT/controller/requirements.txt"
[ -x "$OPT/ui/venv/bin/python" ] || python3 -m venv "$OPT/ui/venv"
"$OPT/ui/venv/bin/pip" install -q --upgrade pip
"$OPT/ui/venv/bin/pip" install --progress-bar off -r "$OPT/ui/requirements.txt"
# The services cannot write __pycache__ (read-only root), so compile everything now.
"$OPT/controller/.venv/bin/python" -m compileall -q "$OPT/controller" -x '/\.venv/' || true
"$OPT/ui/venv/bin/python" -m compileall -q "$OPT/ui" "$OPT/controller" -x '/(\.venv|venv)/' || true

# ---- Services -----------------------------------------------------------------------------
say "Services"
install -m 0755 "$OPT/deploy/opentorch-manage" /usr/local/bin/opentorch-manage
for u in $UNITS; do
    install -m 0644 "$OPT/deploy/systemd/$u" "/etc/systemd/system/$u"
done
# The simulated oven: a drop-in that replaces the start command (removed without --simulated).
dropin=/etc/systemd/system/opentorchd.service.d
if [ "$SIMULATED" = yes ]; then
    install -d "$dropin"
    install -m 0644 "$OPT/deploy/systemd/opentorchd-simulated.conf" "$dropin/simulated.conf"
    echo "opentorchd runs the SIMULATED oven"
else
    rm -f "$dropin/simulated.conf"
fi
systemctl daemon-reload
/usr/local/bin/opentorch-manage migrate --noinput
/usr/local/bin/opentorch-manage check
systemctl enable opentorchd.service opentorch-ui.service opentorch-sync.timer opentorch-upload.timer
systemctl restart opentorchd.service opentorch-ui.service
systemctl restart opentorch-sync.timer opentorch-upload.timer

if [ "$TEST_DEVICE" = yes ] && ! grep -qx 'OPENTORCH_UPLOADS=off' "$DATA/ui.env"; then
    printf '\nWARNING: uploads to Register are on in %s on this test device.\n' "$DATA/ui.env"
fi

say "Done"
systemctl --no-pager --lines=0 status opentorchd.service opentorch-ui.service || true
echo
echo "Next: deploy/README.md, from \"Check the services\"."
