# OpenTorch on the Raspberry Pi

This folder installs OpenTorch on the Raspberry Pi 5 at the oven: the supervisor
(`opentorchd`), the browser UI, the timers for Register, and the kiosk on the touchscreen.
Phase 5 in `../replacement-plan.md` gives the steps and the decisions.

**Status (2026-12-18):** written and checked on a Mac only (shell syntax, the UI with
`DEBUG=False` under Daphne, both test suites on Python 3.13). **Not yet tried on the Pi.**
Correct this file when a step is different on the real Pi.

## Files

| File                        | Purpose                                                              |
|-----------------------------|----------------------------------------------------------------------|
| `install.sh`                | Installs or updates everything. Run it again after each `git pull`.  |
| `systemd/`                  | The services and timers (copied to `/etc/systemd/system`).           |
| `opentorchd.toml.template`  | The supervisor's configuration: the serial port, the log folder.     |
| `ui.env.template`           | The UI's settings: secret key, host names, Register URL and key.     |
| `opentorch-manage`          | Runs a Django command of the UI as its user, with its settings.      |
| `opentorch-kiosk`           | Starts Chromium full screen on the touchscreen.                      |
| `kiosk-setup.sh`            | Starts the kiosk when the desktop user logs in.                      |

## What goes where on the Pi

| Path                                  | Contents                                                     |
|---------------------------------------|--------------------------------------------------------------|
| `/opt/opentorch`                      | The git clone, with the venvs (`controller/.venv`, `ui/venv`) |
| `/var/lib/opentorch`                  | The data partition (see "Data partition")                    |
| `/var/lib/opentorch/opentorchd.toml`  | The supervisor's configuration                               |
| `/var/lib/opentorch/ui.env`           | The UI's settings (secret)                                   |
| `/var/lib/opentorch/logs`             | The session logs and records                                 |
| `/var/lib/opentorch/ui`               | The UI database                                              |
| `/run/opentorch/supervisor.sock`      | The supervisor's socket                                      |

| Service or timer         | User           | Task                                                         |
|--------------------------|----------------|--------------------------------------------------------------|
| `opentorchd.service`     | `opentorchd`   | The supervisor. The only user in `dialout`.                  |
| `opentorch-ui.service`   | `opentorch-ui` | The UI on port 80 (Daphne).                                  |
| `opentorch-sync.timer`   | `opentorch-ui` | Every minute: `sync_profiles --if-due`.                      |
| `opentorch-upload.timer` | `opentorch-ui` | Every minute: `upload_sessions`.                             |

Members of the group `opentorch` can use the socket (`ovenctl.py`) and read the logs.
`install.sh` adds the user who runs it.

## 1. Prepare the Pi

1. Write **Raspberry Pi OS (64-bit), with desktop**, to the card with Raspberry Pi Imager. In
   the Imager settings, set:
   - the host name `opentorch`,
   - a user (this file uses `oven`),
   - the Wi-Fi or Ethernet, the time zone,
   - SSH on.
2. Make the data partition before the first boot, if possible. See "Data partition".
3. Start the Pi and connect with SSH: `ssh oven@opentorch.local`.
4. Update the system:
   ```sh
   sudo apt update && sudo apt full-upgrade -y
   ```
5. In `sudo raspi-config`, set:
   - System Options > Boot / Auto Login > **Desktop Autologin**,
   - Display Options > Screen Blanking > **off**,
   - Display Options > On-screen keyboard > **off**, if your version has this item (the
     UI has its own keyboard).

## 2. Data partition

The root filesystem becomes read only (step 6), so the session logs, the UI database and the
settings are on their own ext4 partition, mounted at `/var/lib/opentorch` (decided
2026-12-18).

**The method is not decided yet.** Raspberry Pi OS makes its root partition as large as the
card at the first boot, and a mounted root partition cannot be made smaller. Find and record
here the method that works on the Pi. Possible methods:

- stop the first-boot resize, then make the partition with `fdisk` on the Pi,
- shrink the root partition from another Linux computer,
- use a USB flash drive or SSD as the data disk.

When the partition exists, add it to `/etc/fstab` by its UUID (`sudo blkid`), with
`defaults,noatime`, and check that `mountpoint /var/lib/opentorch` says that it is a mount
point. Do this before `install.sh`.

## 3. Comms check

Do the comms check in `../pi-check.md` before the install, at the oven. After the install,
`opentorchd` holds the serial port: stop it before you use a direct-mode tool
(`sudo systemctl stop opentorchd`, and start it again afterwards).

## 4. Install

The Pi gets the code from GitHub, so push the commits first.

```sh
sudo git clone https://github.com/SuperHouse/OpenTorch.git /opt/opentorch
sudo /opt/opentorch/deploy/install.sh
```

At the first install, `install.sh` makes the two configuration files. Then:

1. Set the Register URL and the oven's API key:
   ```sh
   sudo nano /var/lib/opentorch/ui.env
   ```
   `REGISTER_API_URL` must start with `https://`.
2. Check the port in `/var/lib/opentorch/opentorchd.toml` against
   `ls /dev/serial/by-id/`.
3. Restart both services:
   ```sh
   sudo systemctl restart opentorchd opentorch-ui
   ```
4. Log out and log in again, so that your user is in the group `opentorch`.

## 5. Check the services

```sh
systemctl status opentorchd opentorch-ui
systemctl list-timers 'opentorch-*'
journalctl -u opentorchd -f              # every event of the supervisor
/opt/opentorch/controller/.venv/bin/python /opt/opentorch/controller/ovenctl.py status
opentorch-manage sync_profiles           # expect: the oven and the profiles from Register
```

Expected:

- `opentorchd` is active, and its journal shows `opentorchd: /dev/serial/by-id/..., socket
  /run/opentorch/supervisor.sock`. It sends heat-off at start-up.
- `opentorch-ui` is active.
- In a browser on the LAN, http://opentorch.local/ shows the login page.

If the adapter is not plugged in, `opentorchd` stops at start-up, and systemd starts it again
every 5 seconds. The UI shows NO SERVICE until then.

## 6. Kiosk

```sh
sudo /opt/opentorch/deploy/kiosk-setup.sh oven
sudo reboot
```

After the boot, the touchscreen shows the login page with the on-screen keyboard. Chromium
uses scale 1.5, so the 1920 x 1200 screen shows the 1280 x 800 CSS px of the operator view.
Change it with `OPENTORCH_KIOSK_SCALE` in `opentorch-kiosk`, if necessary.

To check on the Pi: that labwc uses the user's `~/.config/labwc/autostart` (no taskbar), that
the touch input goes to the right screen, and that the operating system's own keyboard does
not come up.

## 7. Read-only root

1. Check that the data partition is mounted (step 2).
2. In `sudo raspi-config`: Performance Options > Overlay File System > **enable**, then reboot.
3. Check that `findmnt -n -o FSTYPE /` says `overlay`.
4. Check that the data survives: run a short session on the simulator or the oven, reboot,
   and check that the session is on the Logs page.

With the overlay on, every change outside `/var/lib/opentorch` is lost at the next boot.
This includes the kiosk's browser profile, so an operator must log in again after a boot.

## Update

1. Wait until the oven is IDLE or OFF. `install.sh` refuses to run during a session or its
   cool-down, because a restart of `opentorchd` sends heat-off.
2. Turn the overlay off: `sudo raspi-config` > Performance Options > Overlay File System >
   **disable**, then reboot.
3. Get the new code and install it:
   ```sh
   sudo git -C /opt/opentorch pull
   sudo /opt/opentorch/deploy/install.sh
   ```
4. Turn the overlay on again and reboot.

## Not here yet

- The hardware watchdog (safety rule 4): a relay in the heater contactor's coil circuit, held
  by `opentorchd`. Phase 5, step 4.
- The operator procedure. Phase 5, step 5.
