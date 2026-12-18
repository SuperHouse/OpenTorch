#!/bin/sh
# Install or update OpenTorch on the Raspberry Pi at the oven (deploy/README.md).
#
#   sudo /opt/opentorch/deploy/install.sh
#
# Run it from the git clone at /opt/opentorch, with the overlay (read-only root) off. It can be
# run again after each `git pull`: it keeps the configuration files and the data, and it
# refuses to restart opentorchd while the oven is heating or cooling down.
set -eu

OPT=/opt/opentorch
DATA=/var/lib/opentorch
UNITS="opentorchd.service opentorch-ui.service opentorch-sync.service opentorch-sync.timer opentorch-upload.service opentorch-upload.timer"

say() { printf '\n== %s\n' "$*"; }
die() { printf '\ninstall.sh: %s\n' "$*" >&2; exit 1; }

# ---- Checks -------------------------------------------------------------------------------
[ "$(id -u)" -eq 0 ] || die "run it with sudo"
here=$(cd "$(dirname "$0")/.." && pwd)
[ "$here" = "$OPT" ] || die "the clone must be at $OPT (it is at $here): the units use that path"
if [ "$(findmnt -n -o FSTYPE /)" = "overlay" ]; then
    die "the overlay (read-only root) is on, so the install would be lost at the next boot. Turn it off first (deploy/README.md, \"Update\")"
fi
if ! mountpoint -q "$DATA" 2>/dev/null; then
    printf '\nWARNING: %s is not a mount point. With the overlay on, data on the root\n' "$DATA"
    printf 'filesystem is lost at each boot. See "Data partition" in deploy/README.md.\n'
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
    sed -e "s|@SECRET_KEY@|$key|" -e "s|@HOSTNAME@|$host|g" "$OPT/deploy/ui.env.template" > "$DATA/ui.env.new"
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
"$OPT/controller/.venv/bin/pip" install -q -r "$OPT/controller/requirements.txt"
[ -x "$OPT/ui/venv/bin/python" ] || python3 -m venv "$OPT/ui/venv"
"$OPT/ui/venv/bin/pip" install -q --upgrade pip
"$OPT/ui/venv/bin/pip" install -q -r "$OPT/ui/requirements.txt"
# The services cannot write __pycache__ (read-only root), so compile everything now.
"$OPT/controller/.venv/bin/python" -m compileall -q "$OPT/controller" -x '/\.venv/' || true
"$OPT/ui/venv/bin/python" -m compileall -q "$OPT/ui" "$OPT/controller" -x '/(\.venv|venv)/' || true

# ---- Services -----------------------------------------------------------------------------
say "Services"
install -m 0755 "$OPT/deploy/opentorch-manage" /usr/local/bin/opentorch-manage
for u in $UNITS; do
    install -m 0644 "$OPT/deploy/systemd/$u" "/etc/systemd/system/$u"
done
systemctl daemon-reload
/usr/local/bin/opentorch-manage migrate --noinput
/usr/local/bin/opentorch-manage check
systemctl enable opentorchd.service opentorch-ui.service opentorch-sync.timer opentorch-upload.timer
systemctl restart opentorchd.service opentorch-ui.service
systemctl restart opentorch-sync.timer opentorch-upload.timer

say "Done"
systemctl --no-pager --lines=0 status opentorchd.service opentorch-ui.service || true
echo
echo "Next: deploy/README.md, from \"Check the services\"."
