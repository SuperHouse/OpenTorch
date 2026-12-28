# OpenTorch on the Raspberry Pi

This folder installs OpenTorch on the Raspberry Pi 5 at the oven: the supervisor
(`opentorchd`), the browser UI, the timers for Register, and the kiosk on the touchscreen.
Phase 5 in `../replacement-plan.md` gives the steps and the decisions.

**Status (2026-12-28):** in use on the test Pi (`opentorch-test`: a Pi 5 with 4 GB, Raspberry
Pi OS Trixie on an SD card, a USB memory stick as the data disk, the final 10.1" 1920 x 1200
touchscreen), on the real oven since 2026-12-27. Steps 1 to 7 work on it; the read-only root
(step 7) is off while the UI is still being changed. Not yet done: the live controller (host
`opentorch`), the hardware watchdog, and the operator procedure (Phase 5, steps 4 to 6, in
`../replacement-plan.md`). Correct this file when a step is different on the real Pi.

**After every `git pull`, run `install.sh`.** The pull updates the OpenTorch code, but only
`install.sh` updates the Python packages in the venvs (for example a new `register-satellite`
tag: on 2026-12-28 the Pi still had the old one after a pull and a reboot).

## Files

| File                                 | Purpose                                                             |
|--------------------------------------|---------------------------------------------------------------------|
| `install.sh`                         | Installs or updates everything. Run it again after each `git pull`. |
| `systemd/`                           | The services and timers (copied to `/etc/systemd/system`).          |
| `opentorchd.toml.template`           | The supervisor's configuration: the serial port, the log folder.    |
| `ui.env.template`                    | The UI's settings: secret key, host names, Register URL and key.    |
| `opentorch-manage`                   | Runs a Django command of the UI as its user, with its settings.     |
| `opentorch-kiosk`                    | Starts Chromium full screen on the touchscreen.                     |
| `kiosk-setup.sh`                     | Starts the kiosk when the desktop user logs in.                     |
| `systemd/opentorchd-simulated.conf`  | Test devices: opentorchd runs the simulated oven.                   |
| `udev/70-opentorch-serial.rules`     | The serial adapter's group: `dialout`, for opentorchd.              |
| `sysctl/90-opentorch-writeback.conf` | Data to the disk within about 5 s (less loss in a power cut).       |

## What goes where on the Pi

| Path                                 | Contents                                                      |
|--------------------------------------|---------------------------------------------------------------|
| `/opt/opentorch`                     | The git clone, with the venvs (`controller/.venv`, `ui/venv`) |
| `/var/lib/opentorch`                 | The data SSD (see "2. Data SSD")                              |
| `/var/lib/opentorch/opentorchd.toml` | The supervisor's configuration                                |
| `/var/lib/opentorch/ui.env`          | The UI's settings (secret)                                    |
| `/var/lib/opentorch/logs`            | The session logs and records                                  |
| `/var/lib/opentorch/ui`              | The UI database                                               |
| `/run/opentorch/supervisor.sock`     | The supervisor's socket                                       |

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
2. Start the Pi and connect with SSH: `ssh oven@opentorch.local`.
3. Update the system:
   ```sh
   sudo apt update && sudo apt full-upgrade -y
   ```
4. In `sudo raspi-config`, set:
   - System Options > Boot / Auto Login > **Desktop Autologin**,
   - Display Options > Screen Blanking > **off**,
   - Display Options > On-screen keyboard > **off**, if your version has this item (the
     UI has its own keyboard).

## 2. Data SSD

The root filesystem becomes read only (step 7), so the session logs, the UI database and the
settings are on a **USB SSD** (or a USB memory stick, see below), mounted at `/var/lib/opentorch` (decided 2026-12-18; a second
partition on the SD card needs Linux before the first boot, because the current Raspberry Pi
OS grows its root partition at the first boot).

**Power:** use the official 27 W (5 V 5 A) supply. With a 3 A supply the Pi 5 limits all USB
ports together to 600 mA, which is not enough for most SSDs.

**CAUTION: the next commands erase the disk. Make sure that you have the SSD, not another
disk.**

1. Connect the SSD to a blue USB 3 port. If the desktop mounts it (a disk used before), unmount
   it first: `sudo umount /dev/sda?*`.
2. Find its name. **Expected:** one disk of the SSD's size, usually `sda`, with no mount
   point:
   ```sh
   lsblk -o NAME,SIZE,MODEL,MOUNTPOINTS
   ```
3. Make one ext4 partition with the label `opentorch-data` (here for `sda`). The `wipefs`
   lines remove what a disk used before still holds (for example an installer image):
   ```sh
   sudo wipefs -a /dev/sda?*
   sudo wipefs -a /dev/sda
   sudo parted /dev/sda --script mklabel gpt mkpart data ext4 0% 100%
   sudo mkfs.ext4 -L opentorch-data /dev/sda1
   ```
4. Add it to `/etc/fstab` and mount it:
   ```sh
   sudo mkdir -p /var/lib/opentorch
   echo 'LABEL=opentorch-data /var/lib/opentorch ext4 defaults,noatime,nofail,x-systemd.device-timeout=15s 0 2' | sudo tee -a /etc/fstab
   sudo systemctl daemon-reload
   sudo mount /var/lib/opentorch
   mountpoint /var/lib/opentorch
   ```
   **Expected:** `/var/lib/opentorch is a mountpoint`.

`nofail` lets the Pi boot without the SSD (with SSH, to repair it). The OpenTorch services
then do not start (`RequiresMountsFor` in their units), and `install.sh` refuses to run.

A real SSD (with its own controller, in a good USB 3 enclosure) with the official 27 W
power supply is the better choice. A USB memory stick works, and the test Pi uses one since
2026-12-27 (SSDs cost too much at present, Jon), but it is less reliable: on the test Pi the
first memory stick failed after about a week (2026-12-27). Its read errors (`I/O error, dev sda`) made the Pi reboot in a
loop at the splash screen, and `nofail` did not prevent it. **If the Pi does not boot past the
splash screen, unplug the data disk.** If it then boots, the data disk is the fault. To see the
boot messages, remove `quiet splash` from `cmdline.txt` on the SD card's boot partition.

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

If the adapter is not plugged in, `opentorchd` starts in state OFF and the UI shows "USB serial
adapter not found". The service opens the port when the adapter is plugged in (since
2026-12-22; before, it stopped and systemd started it again every 5 seconds).

## 6. Kiosk

```sh
sudo /opt/opentorch/deploy/kiosk-setup.sh oven
sudo reboot
```

After the boot, the touchscreen shows the login page with the on-screen keyboard. Chromium
uses scale 1.5, so the 1920 x 1200 screen shows the 1280 x 800 CSS px of the operator view.
Change it with `OPENTORCH_KIOSK_SCALE` in `opentorch-kiosk`, if necessary.

The kiosk script and Chromium write to `~/.cache/opentorch-kiosk.log` of the desktop user (the
log of the boot before is `opentorch-kiosk.log.1`). Read it if the screen stays white.

The kiosk waits up to 60 s for the network time sync before it starts Chromium. The Pi has no
RTC battery, so after a boot its clock can be hours wrong. A clock jump while Chromium runs
stops Chromium's network service and the page stays white (2026-12-23). If the sync comes
later than 60 s, the script restarts Chromium once at the sync. To recover by hand over SSH:
`pkill -x chromium` (the script starts it again).

Sometimes Chromium's network service crashes about a minute after the start (2026-12-23 and
12-24; the cause is not yet known, and the clock jump of 2026-12-23 was probably not it). The
page then stays white and sends no heartbeats (`ovenctl.py status` shows "Open UIs: 0"). If
"Network service crashed" comes in the log in the first 3 minutes, the script restarts
Chromium (at most 3 times after a boot) and writes "the network service crashed after the
start, restart chromium" to the log.

To look at the kiosk page with Chrome DevTools (for example while the screen is white), on the
Mac:

```sh
ssh -N -L 9222:localhost:9222 oven@opentorch-test.local
```

Then open `http://localhost:9222` in Chrome on the Mac, or add `localhost:9222` under
"Configure" at `chrome://inspect`, and click "inspect" for the page. The port is on
127.0.0.1 of the Pi only, but any program on the Pi can use it to control the kiosk.

To check on the Pi: that labwc uses the user's `~/.config/labwc/autostart` (no taskbar), that
the touch input goes to the right screen, and that the operating system's own keyboard does
not come up.

## 7. Read-only root

1. Check that the data SSD is mounted (step 2).
2. In `sudo raspi-config`: Performance Options > Overlay File System > **enable** (Yes), and
   the boot partition write-protected (Yes). Reboot.
3. **Limit the overlay to the root.** By default overlayroot also puts an overlay on the other
   file systems under `/`, the data disk too: its writes then go to RAM and are lost at each
   boot (seen 2026-12-22: `/var/lib/opentorch` was an overlay). Add `:recurse=0`:
   ```sh
   sudo mount -o remount,rw /boot/firmware
   sudo sed -i 's/^overlayroot=tmpfs /overlayroot=tmpfs:recurse=0 /' /boot/firmware/cmdline.txt
   sudo reboot
   ```
   Do this again each time the overlay is turned on with `raspi-config`.
4. Check:
   - `findmnt -n -o FSTYPE /` says `overlay`;
   - `findmnt -n -o SOURCE,FSTYPE,OPTIONS /var/lib/opentorch` says `/dev/sda1 ext4 rw,…`, **not**
     `overlay`;
   - `findmnt -n -o OPTIONS /boot/firmware` starts with `ro`.
5. Check that the data survives: run a short session on the simulator or the oven, reboot,
   and check that the session is on the Logs page.

With the overlay on, every change outside `/var/lib/opentorch` is lost at the next boot.
This includes the kiosk's browser profile, so an operator must log in again after a boot.

## Test device (EDATEC CM4 panel)

**Not used (2026-12-21):** the test Pi 5 (`opentorch-test`) took its place. This section is
kept in case the panel is needed again.

For tests away from the oven (2026-12-18): an EDATEC 10.1" panel PC with a Compute Module 4
(ED-HMI2020-101C). It is a Pi 4 class computer with a 1280 x 800 touchscreen, the size of
the operator view.

> **CAUTION:** The panel is on loan. Its eMMC holds the system of another project, and
> nobody knows a login for that system. Make a full image of the eMMC, and check it, before
> you write anything to the eMMC. To give the panel back, write the image back.

Write to the eMMC and read it (EDATEC user manual, sections 1.4.2 and 6.2):

1. Disconnect the power. Connect the computer to the panel's **USB 2.0** port, the only
   Type-A port that is not USB 3.0. The other ports do not work for this.
2. Hold the **PROGRAMMING** button, connect the power, and release the button when the red
   PWR LED comes on. The green ACT LED does not flash.
3. On the computer, run `sudo rpiboot` (from https://github.com/raspberrypi/usbboot). The
   eMMC then shows as a USB disk. Do not let the computer format it.
4. Copy the whole disk to an image file (about 16 to 32 GB), read it a second time, and
   compare the checksums. Keep the image out of Dropbox.

From a Mac with USB-C ports, two USB-C to USB-A cables did not work (2026-12-19): the Mac
saw no USB device. EDATEC uses a USB-A to USB-A cable from a PC, or a Raspberry Pi as the
host (application note AN46). Try it from a Raspberry Pi next.

Differences from the Pi at the oven:

- **Operating system:** Raspberry Pi OS **Bookworm** 64-bit with desktop, plus EDATEC's
  firmware package (`ed-install.sh hmi2020_101c`). EDATEC does not support Trixie on this
  panel yet. The tests pass on Bookworm's Python 3.11.
- **Host name:** use another name, for example `opentorch-test`, so that it is not mistaken
  for the oven.
- **No data SSD and no read-only root.** Skip steps 2, 3 and 7.
- **The simulated oven, and no uploads to Register:**
  ```sh
  sudo /opt/opentorch/deploy/install.sh --test-device --simulated
  ```
  `--simulated` makes opentorchd run the simulated oven. Its sessions are marked
  `simulated` in their records, and the UI keeps them "Local only". `--test-device` writes
  `OPENTORCH_UPLOADS=off` in a new `ui.env`: nothing is sent to Register, also not a draft
  saved with "Save as version". Login and the profile sync use the real Register (set its URL
  and the oven's key in `ui.env`, as at the oven).
- **Kiosk at scale 1:**
  ```sh
  sudo /opt/opentorch/deploy/kiosk-setup.sh oven 1
  ```

To use the panel at the oven later (with the FTDI adapter), run `install.sh --test-device`
without `--simulated`.

To change between the simulated and the real oven on a test device (only in IDLE or OFF; the
overlay must be off):

```sh
sudo /opt/opentorch/deploy/install.sh --test-device --simulated   # simulated oven on
sudo /opt/opentorch/deploy/install.sh --test-device               # real oven (FTDI adapter)
systemctl status opentorchd --no-pager | head -n 12               # which mode?
```

In simulated mode, the status shows `Drop-In: ... simulated.conf` and `opentorchd.py --fake`.
Keep `--test-device` in both commands. Uploads stay off because `OPENTORCH_UPLOADS=off` stays
in `/var/lib/opentorch/ui.env` (`install.sh` does not replace an existing `ui.env`), so
sessions with the real oven are not uploaded from a test device either.

## Update

1. Wait until the oven is IDLE or OFF. `install.sh` refuses to run during a session or its
   cool-down, because a restart of `opentorchd` sends heat-off.
2. Turn the overlay off: `sudo raspi-config` > Performance Options > Overlay File System >
   **disable** (No), and the boot partition writable (No). `raspi-config` does not remove
   `overlayroot=tmpfs:recurse=0` from `cmdline.txt` (2026-12-22), so remove it by hand before
   the reboot:
   ```sh
   sudo mount -o remount,rw /boot/firmware
   sudo sed -i 's/^overlayroot=[^ ]* //' /boot/firmware/cmdline.txt
   sudo reboot
   ```
   After the boot, `findmnt -n -o FSTYPE /` must say `ext4`.
3. Get the new code and install it:
   ```sh
   sudo git -C /opt/opentorch pull
   sudo /opt/opentorch/deploy/install.sh
   ```
4. Turn the overlay on again, set `recurse=0` again (step 7.3), and reboot.

## Not here yet

- The hardware watchdog (safety rule 4): a relay in the heater contactor's coil circuit, held
  by `opentorchd`. Phase 5, step 4.
- The operator procedure. Phase 5, step 5.
