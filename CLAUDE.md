# OPENTORCH: Torch R350 reflow oven reverse engineering and replacement controller

This folder holds the vendor PC control software for a Torch R350 reflow oven, screenshots, logs, manuals, bus captures, and the plan for an in-house replacement controller. The goal is to replace the vendor software with our own system (Raspberry Pi + touchscreen at the oven).

Analysis started 2026-10-11. Items marked **(inferred)** are not confirmed.

## Start here (status at 2026-12-22)

- **The protocol is known and our own code drives the oven.** Phase 0 (read-only probe) and Phase 1 (controlled writes) are done. On 2026-11-04 `ovenctl.py` (the Phase 2/3 supervisor) heated all 12 zones to SV 100 for 30 minutes with **0 missed replies in 12,131** (see "Reliability run with heating" under "Our own runs"). Details: "Zone control card protocol", "VFD / inverter protocol", "Live bus captures" (vendor captures) and "Our own runs: Phase 0 and Phase 1" (our own runs, including all Phase 1 results).
- **The vendor software is unsafe and unreliable.** It re-enabled heaters after Stop Heating, its over-temperature cut-off did nothing, and it crashes often. Write-up: [vendor-software-issues.md](vendor-software-issues.md). Keep it updated.
- **Key facts learned in Phase 1 (2026-11-03)**, all needed for the controller design:
  - **Zone 1's AL2 output switches the heater contactor** (and the orange lamp). It is active only while zone 1 runs with AL2 = 400. No other zone heats without it, and **heat-off to zone 1 is a confirmed master cut-off** for all heater mains. PVs rise for about a minute after a stop (heat stored in the plates).
  - **Idle shutdown:** the oven leaves the started state (cards and VFD unpowered, Start lamp and stack light off) about **30 minutes after the heater contactor was last in**, or after Start if it never was. Press the green Start again to continue.
  - **Zone map:** top T1–T4 = Z1, Z3, Z5, Z7; Z9 = top convection zone over B5–B7; bottom B1–B7 = Z2, Z4, Z6, Z8, Z10, Z11, Z12 (table under "Heater layout").
  - `0x1022` is write-only. OUT (`0x1002`) is the calculated PID output, not proof of heating. A sensor card with an open thermocouple reads PV ≈ 1360, OUT 0.
  - **Single missed replies happen while heating** (none when cold), so the comms-loss rule needs retries and a tolerance.
- **Safety rule 10, the conveyor runs while the oven is hot, is done and passed its oven test (2026-11-04)** ([replacement-plan.md](replacement-plan.md); "Conveyor oven test" under "Our own runs"). `ovenctl.py heat` starts the belt (default 5 Hz) before heat-on and refuses to heat unless the VFD reports running; a stopped belt, VFD error or VFD comms loss while heating is a fault; after heat-off or a fault the belt runs until every zone is below 80 °C (`--belt-cool`). `--no-belt` is only accepted up to SV 100. With the lid closed the oven cools so slowly that the 30-minute idle shutdown normally ends the cool-down first (logged as such). Not yet tested on the oven: the conveyor fault while heating (the drive's STOP/RUN switch is dead in REMOTE mode; the VFD comms-loss path can be tested by unplugging the drive's RJ-11, see the README). **Next step:** a full heat-up, hold and stop at reflow temperatures (Phase 3 done test) with `ovenctl.py heat --profile profiles/aim-m8-sac305.toml --minutes 20` ("Reflow profile run" in [controller/README.md](controller/README.md)). Ready since 2026-11-04 and tested on the simulator: the SV cap is now 280 °C, and `--profile` reads per-zone SVs and belt speed from a TOML file. **The GC10 profile file is unconfirmed, and the screenshot it was based on is not trusted:** `Loctite GC10 profile.PNG` was left by the oven's previous owner and must not be relied on without verification (user, 2026-11-16). The file holds the SVs found on the cards on 2026-10-28 (Session 5: 180/180/175/175/170/170/170/170/160/160/255/260), i.e. the previous owner's last loaded settings, and the vendor's 5.44 Hz belt. **No usable saved profile exists in the vendor database** (checked 2026-11-16; see "Database schema"). A real profile must be developed from the paste datasheet and checked with a probe through the oven. The Phase 2/3 code: `oven/devices.py` (ZoneCard, SensorCard, Vfd), `oven/supervisor.py` (state machine and safety rules: stop is final, zone 1 on first and off first, comms-loss and over-temperature faults, unacked heat-offs retried) and `ovenctl.py`. The comms-loss defaults (3 failed polls of 2 reads each) are now decided, from the reliability run.
- **Production paste: AIM M8 no-clean, SAC305** (decided 2026-11-16; TDS `Resources/aimaust_m8_tds.pdf`, which has no profile and refers to AIM's lead-free profile supplement, saved as `Resources/aim-reflow-profile-supplement-lead-free.pdf`; both are published openly by AIM). **Target board profile** (no-clean column): ramp 1–3 °C/s; soak (optional) 150–200 °C for 30–90 s; time above liquidus (217 °C) 30–90 s; peak 230–250 °C; 40 °C to peak 3–4.5 min; cooling no faster than 4 °C/s. First trial settings: `controller/profiles/aim-m8-sac305.toml` (the previous owner's last SVs with the belt at 6.0 Hz instead of 5.44; **a guess, to be tuned with probe runs on T1**). The untrusted `Loctite GC10 profile.PNG` curve has a shape that fits those SVs at 5.44 Hz (by `profile_report.py` on a trace drawn from it: 150 to 200 °C in about 144 s, peak 252 °C, 278 s from 40 °C to peak, 78 s above liquidus), so it is outside the M8 window on peak, 40 °C to peak and soak. **Check a probe pass with `controller/profile_report.py logs/session-<time>.csv`** (README, "Profiling"). The over-temperature rule is neighbour-aware since 2026-11-16 (safety rule 2 in [replacement-plan.md](replacement-plan.md)).
- **Code:** `controller/` (see [controller/README.md](controller/README.md) for set-up and the run procedures): `oven/protocol.py` and `oven/bus.py` (the only code that touches the port), `probe.py` (Phase 0, read-only), `phase1.py` (status, off, heat test, cut-off test, lamp, VFD, watch), `oven/devices.py` + `oven/supervisor.py` + `ovenctl.py` (Phase 2/3: status, off, multi-zone heat), `tests/` (simulator `fake_oven.py`, which models the heater contactor). Tests: `cd controller && .venv/bin/python -m unittest` (or `python3 -m unittest` with any Python that has pyserial). Logs of every oven run: `controller/logs/` and `controller/probe-run.csv`.
- **Running at the oven:**
  - Adapter: genuine **FTDI FT232R** USB-RS232 (serial `BH0109DI`, shows as `/dev/cu.usbserial-BH0109DI`, macOS built-in driver) into the oven's DE9; the in-chassis HEXIN converter stays. Unplug the vendor PC (one master only). No echo.
  - Oven: mains on, E-stop released, **green Start pressed** (cards are unpowered until then). If every device stops answering, it is probably the idle shutdown: press Start.
  - **The venv is per machine and not synced by Dropbox (since 2026-11-24, the same fix as the Testomatic projects).** A venv stores absolute paths, so a synced one breaks on the other Mac (seen 2026-11-03 and 2026-11-16). `controller/.venv` on the MacBook is marked `xattr -w com.dropbox.ignored 1 .venv` (check: `xattr -p com.dropbox.ignored .venv` prints `1`), which removes it from Dropbox and the desktop Mac. **On the desktop Mac, build its own venv** with the README set-up, and mark it ignored straight away, before Dropbox uploads it. Do the same for any new venv in this project. Never copy a venv between the Macs.
  - **Only one program on the serial port at a time.** Claude must not run anything on the port while the user is running a tool (a clash crashed a run on 2026-11-03).
  - Ctrl-C in `phase1.py` and `ovenctl.py` is safe at any time: every exit sends heat-off (zone 1 first).
- **State the cards were left in (2026-11-04):** SV 100 on all 12 zones, zone 1 AL2 = 0; all zones heat-off; conveyor stopped (VFD command 5.00 Hz). Harmless (nothing heats without a heat-on), but before using the vendor software, load and write the project as normal so the SVs are restored. The original values are in "Our own runs: Phase 0 and Phase 1" (snapshot) and the PID values were never changed.
- **Raspberry Pi:** decided 2026-11-03 to keep developing on the Macs (simulator + MacBook at the oven) and move to the Pi at Phase 4. The one-off comms check in [pi-check.md](pi-check.md) **passed on 2026-12-21** on a Pi 5 (see "Our own runs").
- **Platform decided (2026-11-24): Raspberry Pi with a browser UI**; no ESP32-P4 trial. OpenTorch is for the user's own oven, shared openly in case it helps others; **optimise for our own use**, other users are unlikely. **Architecture changed 2026-12-13:** the supervisor runs as its own process (`opentorchd`, the only owner of the serial port) with a Unix socket; `ovenctl.py` and the UI are clients of it; if no UI is open for 5 minutes while heating, the supervisor stops the run (safety rule 11). The UI is a **Django** app (no longer FastAPI) built like `testomatic-ui`, as a **satellite of Register**: Register login, reflow profiles set up in Register and synced to the oven, run logs uploaded to Register; Register gets new `Oven`, `ReflowProfile` and `ReflowRun` models. Look of the SuperHouse Testomatic projects (`~/Dropbox/src/Testomatic-projects`, `register` and `testomatic-ui`: CoreUI 4.3.2, Bootstrap Icons, Chart.js 4.4.0, no build step), all files kept on the device; the touchscreen shows a full-screen operator view based on Register's Display mode. Details: "Architecture", "UI design", "Register integration" and safety rule 11 in [replacement-plan.md](replacement-plan.md). All UI screens are sketched (2026-12-13 to 12-15); see "Where to pick up (2026-12-16)" below.
- **Open small items:** the VFD current scale (2104H: 0.1 A or 0.01 A? check with a clamp meter); what implements the idle timer; whether zone cards show an open thermocouple like the sensor cards.
- **2026-12-27: the test Pi's data stick failed.** After an OS package update the Pi stopped at the splash screen and rebooted in a loop (no SSH). With `quiet splash` removed from `cmdline.txt`, the console showed `I/O error, dev sda, sector 2592 op 0x0:(READ)` (sda = the USB memory stick at `/var/lib/opentorch`; the SD card is mmcblk0), later a line about "too much memory" (exact text not recorded), then a reboot. **Unplugged the stick: the Pi booted normally.** So the stick is the fault, and the update was probably a coincidence **(inferred)**. `nofail` lets the Pi boot without the data disk, but not past one that gives I/O errors. Without the stick, the services then failed ("A dependency job ... failed": the stick's fstab line and `RequiresMountsFor`), and `install.sh --test-device` had written a new empty `ui.env` on the root (core.W001; the Register key was only on the stick). So `install.sh` now refuses, also on a test device, when fstab has an entry for `/var/lib/opentorch` that is not mounted (not yet run on the Pi). Lesson for the live controller: a real SSD (own controller, good USB 3 enclosure) and the official 27 W supply, never a memory stick. Next (Jon, 2026-12-27): build the live controller on a new card from `deploy/README.md` step 1 (host `opentorch`, SSD, `install.sh` without `--test-device`/`--simulated`). Open before live use: OS update policy (image the card before each update), Phase 5 steps 4–6, the RTC battery.
- **Where to pick up (2026-12-24): the kiosk white screen.** Cause found: Chromium's network service crashes about a minute after Chromium starts, and the page stays dead (not the clock jump, as first thought; details under "Test Pi at home, 2026-12-22" in "Our own runs"). Committed and pushed `7074a97`: the kiosk restarts Chromium after such a crash (at most 3 times a boot), and Chrome DevTools through an SSH tunnel (`deploy/README.md`, "6. Kiosk"). The Pi has pulled it and rebooted. **Next:** after a few boots, check `grep -E "kiosk:|Network service" ~/.cache/opentorch-kiosk.log` (and `.log.1`) for how often the safety net fires; if the screen goes white again, inspect the page with DevTools before recovering. Then look for the cause (the 25 s gap in the browser log at start; try `xdg-desktop-portal`). The commands to change between the simulated and the real oven on the test Pi are now in `deploy/README.md` (after "Test device"); Jon has a note of them on the device. Uncommitted: that README addition.
- **Where to pick up (2026-12-22): Phase 5 step 3 (read-only root) is done on the test Pi; issues #5 and #7 are done; Jon is making a series of UI changes.**
  - **The test Pi now:** Pi 5 (4 GB), host `opentorch-test` (`ssh oven@opentorch-test.local`), Trixie on an SD card, a USB memory stick as the data disk at `/var/lib/opentorch`, the final 10.1" 1920 x 1200 screen (Navatek CX101, kiosk scale 1.5). At home, with the **simulated oven** (`install.sh --test-device --simulated`, uploads off). **The overlay is OFF while Jon makes changes (his decision, 2026-12-22): to update, only `sudo git -C /opt/opentorch pull` and `sudo /opt/opentorch/deploy/install.sh --test-device --simulated`.** Do not give the overlay steps unless Jon asks. Turn it on again (README step 7, with `recurse=0`) when the series of changes is over.
  - **Done 2026-12-21 and 12-22** (details under "Our own runs"): the Pi comms check at the oven; the first session through `opentorchd` on the oven (needed a udev rule for the FTDI port's group); opentorchd starts without the USB adapter (state OFF; it caused a white kiosk screen at boot); the read-only root with `recurse=0` (overlayroot had also overlaid the data stick); session files survive a power cut (fsync, writeback sysctl); the update procedure (with a hand step for `cmdline.txt`); the kiosk logs to `~/.cache/opentorch-kiosk.log`. **Issue #7** (`ca678ff`): the chart shows the last 30 minutes in every state, from opentorchd's in-memory `history` request. On the way: the kiosk kept an old `operator.js`, so static files are now sent with `Cache-Control: no-cache` and the kiosk's disk cache is in `$XDG_RUNTIME_DIR` (RAM). **Issue #5** (`4d49c59`): every page has the dashboard's top bar and menu (`core/partial-op-bar.html`, `static/js/opbar.js`; the other pages on `core/base-op.html` with `static/css/page.css`); the CoreUI sidebar is gone; every page asks before a log-out while heating. All checked on the Pi. All code is committed; only this resume point is newer.
  - **Open decisions (Jon):** **issue #6** (buttons in Settings): no "Exit to desktop" (dropped: the kiosk's autostart replaces the desktop session, so there is no desktop behind it). A Shutdown button is on hold: maybe not needed, because a power cut is safe with the overlay on. If wanted: only in IDLE or OFF (a shutdown in COOLING stops the belt while hot, rule 10), a polkit rule that lets `opentorch-ui` power off, a confirmation dialog. Either way, "cut the power only in IDLE or OFF" belongs in the operator procedure. **The Pi 5 RTC battery:** with the overlay, the Pi boots with an old time after a power cut until the network time sync, so a session before the sync would get a wrong time stamp. Fix: the official RTC battery on J5 BAT, charging on with `dtparam=rtc_bbat_vchg=3000000`.
  - **Next steps:** (1) Jon's further UI changes (GitHub issues). (2) At the oven: reinstall without `--simulated` (`install.sh --test-device`), then the first session from the touchscreen (check the synced profile's SVs first; reflow SVs make it the Phase 3 done test, the first M8 probe pass). (3) Phase 5 step 4, the watchdog: trace the heater contactor's coil circuit first (open proposal: pulse only while HEATING/READY). (4) Step 5, the operator procedure; step 6, the done test; a Pi set up as `opentorch` with an SSD. Also open: the first real session upload to Register.
  - **Notes for the Pi:** `sudo git -C /opt/opentorch …` (the repository belongs to root, so plain `git` refuses it). The kiosk's autostart (`~/.config/labwc/autostart`) replaces `/etc/xdg/labwc/autostart`, so `kanshi` (saved display settings) does not start; add it in `kiosk-setup.sh` if a display setting must stick. **Register accepts device API keys only from its `API_ALLOW_IPV4_SUBNET` networks** (Jon added his home IPv4 address on 2026-12-21); a 401 from a new place means that list, not a bad key. The EDATEC CM4 panel (on loan, no login, eMMC to image first) is not needed now.
- **Where to pick up (2026-12-18): Phase 5 started.** Decided (Jon, 2026-12-18): **Raspberry Pi 5** (on hand), the **hardware watchdog relay in series with the heater contactor's coil**, and a **separate data partition** (`/var/lib/opentorch`) under a read-only root. **Step 1 done on the Mac (not yet tried on the Pi):** `deploy/` (`install.sh`, systemd units for `opentorchd`, `opentorch-ui` and two timers, the config templates, `opentorch-manage`, the kiosk scripts); the UI now takes `OPENTORCH_ENV_FILE` and `OPENTORCH_DB`, logs to stderr, and serves its static files itself (`ui/conf/asgi.py`). Both test suites pass on Python 3.13 (Pi OS Trixie) as well as 3.14 (Homebrew `python@3.13` installed on the MacBook for this). **Step 2, the Pi bring-up, started 2026-12-18:** the system on an SD card, **the data on a USB SSD** (decided 2026-12-18: a second partition on the card would need Linux before the first boot). Follow [deploy/README.md](deploy/README.md) from "1. Prepare the Pi". **For now, a test device (Jon, 2026-12-18): an EDATEC CM4 10.1" panel** at home, with the simulated oven and no SSD ("Test device" in `deploy/README.md`: `install.sh --test-device --simulated`, `kiosk-setup.sh oven 1`). **Pi 5 test bring-up done (2026-12-21), at home:** a Pi 5 (4 GB) with Trixie on an SD card, a USB memory stick as the data disk (README step 2), `install.sh --test-device --simulated`, host `opentorch-test`, a 7" HDMI screen (MPI7002, 1024 x 600, so the dashboard stacks below 1200 CSS px: expected). Steps 1, 2, 4, 5 and 6 of `deploy/README.md` worked; the kiosk, login through Register, the on-screen keyboard, the profile sync and a simulated session work. Fixed on the way (committed `596d671`, `60130d1`): Chromium must run with `--ozone-platform=wayland` (white window through XWayland), the image had no Chromium (`kiosk-setup.sh` installs it), `keyboard.js` did not open on the autofocus email field. **Register accepts device API keys only from `API_ALLOW_IPV4_SUBNET`**: from home every call got 401 until Jon added the home IPv4 address there (2026-12-21); a 401 from a new place means this, not a bad key. Next: steps 3 (comms check) and 7 (overlay) need the oven or can be tried on this Pi; then step 4 of Phase 5 (watchdog). The EDATEC panel is not needed for now. **Test device not yet set up (2026-12-19):** the panel (ED-HMI2020-101C) is on loan with another project's system on its eMMC and no known login, so image the eMMC first (procedure and CAUTION in `deploy/README.md`). From the MacBook, `rpiboot` (built in `~/src/usbboot`) never saw the panel in programming mode, with two USB-C to USB-A cables in its USB 2.0 port; next try from a Raspberry Pi as the host (EDATEC AN46), when Jon has one with him. EDATEC supports Bookworm only on this panel. Since 2026-12-18 simulated sessions are never uploaded (`simulated` in the session record), and `OPENTORCH_UPLOADS=off` stops all uploads on a test device. Tests pass on Python 3.11, 3.13 and 3.14 (Homebrew `python@3.11` and `python@3.13` installed on the MacBook). The Pi clones from GitHub, so push first. Then step 3 (overlay), step 4 (watchdog: trace the contactor coil circuit first; open proposal: pulses only while HEATING/READY, as a second cut-off), step 5 (operator procedure), step 6 (done test). Details: "Phase 5 steps" in [replacement-plan.md](replacement-plan.md).
- **Where to pick up (2026-12-16): UI design and the Register plan are done; two tracks can go next.**
  - **Done 2026-12-13 to 12-16 (no code changed):** every UI screen sketched on the design canvas (operator view in all six states and dark mode, profiles, tuning, run history, settings, login with an on-screen keyboard, probe calibration, wall display). Canvas: https://claude.ai/artifact/XB3FMnLGYFHgTKVrCysUzN (private claude.ai artifact); **its source is in `design/ui-canvas/`** (README there says how to republish). Decisions recorded in [replacement-plan.md](replacement-plan.md): "Screens", "Tuning on the oven" (drafts, revisions, SV changes during a draft session, safety rule 12), "Oven states" (OFF, IDLE, HEATING, READY, COOLING, FAULT; READY = every zone within ±10 °C of its SV for 3 minutes; state colours fill the top bar; buttons never use a state colour), safety rule 11 (only a logged-in page counts for the heartbeat), "Register integration" (summary of `register/REFLOW_PLAN.md`, issues register#168–#172).
  - **Next, oven track:** the Phase 3 done test below (first M8 probe pass). Also wanted from the oven: check the READY rule numbers against a real session log, check whether the E-stop removes card power (run `ovenctl status` and press it), and time the belt speed.
  - **Next, software track:** Phase 3 supervisor work for the new design: ~~the six oven states, the READY rule~~ (done 2026-12-16 on the simulator, see below), ~~the `opentorchd` service with its socket, safety rule 11~~ (done 2026-12-16 on the simulator, see below), ~~`set` with safety rule 12~~ (done 2026-12-16 on the simulator). Left for Phase 4, because they need the paste list from Register: stored drafts, and the TOML import as a stored draft. **The supervisor work for Phase 3 is now complete except for the oven tests.** Register side: ~~register#168 (models)~~, ~~register#169 (staff pages)~~, ~~register#170 (oven key, operator login, settings sync)~~ done 2026-12-16. **The oven can now log in and sync profiles, so Phase 4 (the UI) can start.** Endpoints: `register/API.md`, "Reflow Oven Endpoints". ~~register#171 (uploads of settings, runs and probe passes)~~ done 2026-12-16, ~~register#172 (run pages)~~ done 2026-12-17. **The Register side is complete.** **Changed 2026-12-17 (after the canvas was sketched): no process window.** A paste profile is now one form without versions: the paste and a target curve of four phases (Heat, Soak, Spike, Cool: temperature and time), and a probe pass is compared with that curve, in Register and in `profile_report.py`. The API has no `window`, `in_window` or `checks`, and gives and takes `profile` / `profile_id`, not a profile version. The canvas sketches still show the window. Register's `reflow/sessionlog.py` reads our session log CSV, so a change to its columns, the `HEAT ON` event text or the `open` / `miss:` notes needs a change there too.
  - **Six oven states done in `oven/supervisor.py` (2026-12-16, 93 tests pass; not yet run on the oven).** `sup.heating` is true in HEATING and READY. **READY band is now ±10 °C** (decided 2026-12-16; real logs showed ±5 °C was too tight: 24.6 min to READY at SV 100, and never in the 10-minute run). Check on the first profile run whether Z9/Z10, beside hotter zones, ever get within it; see "Oven states" in [replacement-plan.md](replacement-plan.md). Also fixed: zone 1's AL2 = 0 is now retried with its heat-off after a total bus loss, and misses from before a run no longer count towards its comms-loss fault.
  - **`set` / safety rule 12 done (2026-12-16, 134 tests pass; not yet run on the oven):** `ovenctl.py set 11=250 12=-5 --belt-hz 5.8` changes a session in progress. Details under rule 12 in [replacement-plan.md](replacement-plan.md).
  - **`opentorchd` done (2026-12-16; not yet run on the oven).** `controller/opentorchd.py` owns the port; `ovenctl.py` without `--port` is its client (`status`, `heat`, `watch`, `stop`, `reset`, `belt`), and with `--port` or `--fake` it is the direct mode as before. Use and first oven test: "The service" in [controller/README.md](controller/README.md). Decisions: "Why the supervisor is a separate process" in [replacement-plan.md](replacement-plan.md). Also changed for all tools: the serial port is now locked, and an unplugged adapter counts as comms loss (before, it crashed the program).
  - **"Run" is now "session" everywhere (2026-12-18),** in OpenTorch and Register: a conveyor oven holds its settings for the day, and the part that repeats is a probe pass. New logs are `logs/session-<time>.csv`, written by `oven/sessionlog.py`; the socket status has `session`, not `run`. In Register: `ReflowSession`, `POST reflow/sessions/`, `session_uuid`. Older logs and the records of past test runs keep "run". The canvas sketches still say "Run history". Register's Reflow pages are now one sidebar item with the tabs Profiles, Ovens and Log. Details: "Register integration" in [replacement-plan.md](replacement-plan.md).
  - **Phase 4 started (2026-12-18): steps 1 to 5 are done** on the Mac: the `ui/` skeleton (Django 5.2, login through `register-satellite`, the settings page, all front-end files local in `ui/static/vendor/`), **the profile sync from Register** (`ui/profiles/`: `manage.py sync_profiles [--if-due]`, "Update now", the Profiles page, "Use this profile") **the operator view** (`ui/operator_view/`, at `/`, called "Dashboard" in the UI: zone tiles, chart, Start / Stop, heartbeat, the six states; live data as SSE, so `runserver` is now Daphne's) and **the session history with the uploads to Register** (`ui/oven_sessions/`, `manage.py upload_sessions`; opentorchd now writes a JSON session record beside each log, with the `session_uuid`) and **tuning** (`ui/tuning/`: "Tune" on the Profiles page makes a draft in the UI database, the Tune page steps SVs and the belt, "Apply" makes a revision and, during the draft's own session, sends `set`; "Save as version" uploads it to Register, `POST reflow/settings/`, as the next version or, after a 409 / 404, as a new set; decided 2026-12-18: drafts in the UI only, **no TOML import**, anyone who can log in may tune; profiles now carry `paste_id`). 118 UI tests and 142 controller tests pass with `cd ui && .venv/bin/python manage.py test` (the operator view tests need `requirements-dev.txt` for pyserial). Checked by eye on the simulator (`opentorchd.py --fake`) at 1280, 1200, 800 and 400 px; **not yet tried with the oven.** Set-up and use: [ui/README.md](ui/README.md). The steps and their decisions are under "Phase 4 steps" in [replacement-plan.md](replacement-plan.md); **Step 6, the rest of the screens, is done too (2026-12-18; 133 UI tests, 143 controller tests):** Settings with the supervisor's limits (new read-only `config` socket request), the on-screen keyboard (kiosk only, `OPENTORCH_KEYBOARD`), probe passes found automatically in the session log and saved or discarded by the operator (uploaded with the session or alone), the wall display at `/wall/` (login needed, no heartbeat) and dark mode for each user. Details: Phase 4 step 6 in [replacement-plan.md](replacement-plan.md). **Phase 4 is now complete on the simulator; next are the oven tests** (the Phase 3 done test and the first service and UI session at the oven), then Phase 5 (the Pi, systemd units for opentorchd, the UI and the timers). **The pass upload has not yet been tried against the real Register either.** **The settings upload has not yet been tried against the real Register.** Login and the profile sync work against the real Register. **The session upload has not yet been tried with a real session:** the only upload to the real Register so far was a test leak on 2026-12-18 (a fake session, heat-on 18-Dec-2026 14:40:06, operator op@example.com, log `session-20261218-144002.csv`; to delete in Register). The test runner now points Register at an address that never answers. The UI venv is per machine and Dropbox-ignored, like `controller/.venv`: `ui/.venv` on the desktop Mac (with `register-satellite` from the local checkout, `pip install -e`), `ui/venv` on the MacBook (from `requirements.txt`, which installs the `v0.1.0` tag from GitHub, pushed 2026-12-18); both names are in `.gitignore`. **`REGISTER_API_URL` in `ui/.env` must start with `https://`** (2026-12-18: without it every Register call failed and login fell back to the empty local password cache; `manage.py check` now warns, core.W002). First connection from the MacBook to `https://portal.superhouse.tv` with the oven key: `GET reflow/oven/` gave oven "R350", type "Torch R350", 12 zones.
  - **Committed (2026-12-16):** `CLAUDE.md`, `replacement-plan.md` and `design/ui-canvas/` in `cd8f1f1`. In Register: `REFLOW_PLAN.md` and `CLAUDE.md` in `bf598a2` and `cfbb1d6` (issue numbers added).
- **Where to pick up (2026-11-16):** the next oven session is the Phase 3 done test with the first M8 probe pass: `ovenctl.py heat --profile profiles/aim-m8-sac305.toml --minutes 20`, a scrap board with the probe on T1 sent through during the hold, then `profile_report.py` on the log (controller/README.md, "Reflow profile run" and "Profiling"). Worth doing in the same session: time a mark on the belt over a measured distance at 5.44 and 6.0 Hz (the belt speed calibration is still open). Uncommitted work from 2026-11-16: neighbour-aware over-temperature rule, `profile_report.py` + tests, `profiles/aim-m8-sac305.toml`, `media/zone-positions.svg`, `tools/mdb_dump/`, the platform decision record and these notes.
- **Visual documentation:** the user wants diagrams made as the project goes. Convention: SVG in `media/` (white background of its own so it reads in GitHub light and dark mode; Torch orange `#D9480F` for radiant heaters, amber `#F59E0B` for convection, grey text), linked from the README or the doc it explains. Check a render with `rsvg-convert` before linking. First one: `media/zone-positions.svg`.
- **Work happens on two Macs** that share this folder through Dropbox: a desktop Mac and a MacBook. The MacBook has Saleae Logic 2 and goes to the oven; the desktop Mac does not have Logic 2. Local Claude memory is not shared between them, so **record everything that matters in this file or the linked docs**.
- **The user's working style:** step-by-step instructions, one step at a time, when they are at the oven or in a GUI. Check instructions against the real UI (screenshots in `R350 Screenshots/`) rather than the manual's description.
- **Work is planned in GitHub Issues** (from 2026-11-05) at https://github.com/SuperHouse/OpenTorch. The user will often give an issue number as the starting point instead of full instructions. Read issues with `gh issue list --repo SuperHouse/OpenTorch --state all --json number,title,body,comments` (`gh issue view N` printed nothing on the desktop Mac). Do not action an issue unless asked.
- **Related projects (Register satellite, decided 2026-12-13):** Register and the Testomatic projects are in `~/Dropbox/src/Testomatic-projects` (not a git repository; read its `CLAUDE.md` first, then the `CLAUDE.md` of each repository). For the UI and the Register work, read `register/API.md` and `register/CLAUDE.md` (API, `Tester` model) and `testomatic-ui/CLAUDE.md` (`RegisterAuthBackend`, `register_client.py`, profile sync pattern, `DeviceSettings`). Sessions here can read both repositories (see `.claude/settings.local.json`). Register code changes go in the Register repository, under its own rules. **The Register side is planned in `register/REFLOW_PLAN.md`** (2026-12-16: `reflow` app with `OvenType`, `Oven`, versioned paste profiles and oven settings, `ReflowRun`, `ProbePass`, and the API), as issues register#168 to register#172. #170 is the point where the oven can log in and sync profiles. **Decided 2026-12-18: the UI stays in this repository, in `ui/`.** **The Register client and operator login come from the shared package `register-satellite`** (decided 2026-12-18, made the same day in `~/Dropbox/src/Testomatic-projects/register-satellite`; not a git repository yet), because PhotoBox and later devices need the same code. Its README says how to install and use it.
- The project is a **git repository** (initialised 2026-10-28). `.gitignore` covers `.DS_Store`, `__pycache__`, `.venv`.
- **Rule: never run `git commit` (or push) unless the user specifically asks for a commit.** When asked to *draft* a commit message, give only the text; the user makes the commit.
- **Rule: do not commit Torch vendor material.** The TN software (`TN_1.1.5.7/`) and the Torch manual (PDFs and the extracted `Resources/manual.txt`) are only given out on request and are password protected, so they are in `.gitignore`. Material that the maker publishes openly, such as the Delta VFD-L manual, can be committed. Apply the same test to new third-party files.

## Folder contents

- `TN_1.1.5.7/TN_1.1.5.7.exe`: "TN Series Reflow Control Systems" v1.1.5.7, a .NET Framework WinForms app (C#).
- `TN_1.1.5.7/dog_windows*.dll`, `dogdnert*.dll`: Sentinel HASP ("dog") dongle runtime.
- `TN_1.1.5.7/txt/*.txt`, `txt1/*.txt`: **serial traffic logs** (hex frames, 2014–2026). These are the best evidence available.
- `TN_1.1.5.7/TNDatabase.mdb`: **CORRUPT.** Every page after the header is zeros.
- `TN_1.1.5.7/savePicture/TNDatabase.mdb`: intact copy from 2014. It is Jet 4 with RC4 page encoding.
- `TN_1.1.5.7/en`, `id-ID`: satellite resource DLLs (UI translations).
- `vendor-software-issues.md`: summary of the safety and reliability problems found in the vendor software (the justification for replacing it). Update it when new problems are found.
- `replacement-plan.md`: architecture, safety requirements, phases and hardware for the replacement controller.
- `pi-check.md`: one-off procedure to check the comms chain from a Raspberry Pi (set-up, adapter checks, probe run on the oven). Passed 2026-12-21 on a Pi 5.
- `capture-checklist.md`: the procedure for a bus capture session (Saleae set-up, TN software steps). Section 2 is marked done (Session 8).
- `R350 Capture/`: Saleae Logic 2 captures (`.sal` raw, `.csv` exports). `R350 bus setup.sal` holds the Logic 2 settings (open it, then Start, to reuse them). Sessions 3, 5, 8, 9 and 10 are described under "Live bus captures".
- `tools/decode_capture.py`: decoder for the Logic 2 CSV exports (see "Live bus captures → Method").
- `tools/mdb_dump/`: Jackcess dump of the vendor `.mdb` (set-up in its README).
- `media/`: images for the README and docs, including diagrams (`zone-positions.svg`).
- `R350 Screenshots/`: screenshots of the main console, the control card parameter form, the curve tab and the freq/time form.
- `Resources/Instruction manual V1.0.1.0.pdf`: the vendor's R350 operation manual (English, Ver 1.0.1.2, 2019, 54 pages). Open password **TORCH**, and printing is restricted. `Resources/Instruction manual V1.0.1.0 (unlocked).pdf` is the same file with the encryption removed (pikepdf), so it can be printed. The manual has no protocol details. See "Vendor manual findings".

## The executable cannot be fully decompiled

- Ghidra 12.1.2 has no CIL processor. It loads the file as x86 and finds only the `_CorExeMain` stub.
- ILSpy gives type, field and method signatures. Every method body is a stub that calls the HASP envelope loader (`_299549004._365880557`).
- The real IL is in the managed resource `.protect`, entry `ProtectData`, as a single blob for **HASP feature 890** (40,983 bytes, entropy 7.99). The blob is decrypted by `hasp_decrypt` inside the dongle and then LZMA-decompressed.
- Many string literals are also encrypted. Do not try static decryption again. The only way to get the method bodies is to dump the IL at runtime with the dongle attached.
- Readable without the dongle: class and field names, the UI layout, plaintext string literals, and resources.

### Running the vendor software on another PC (checked 2026-10-28)

- The original install is on a **32-bit Windows 7** PC inside the pick-and-place machine. No Access Database Engine is installed there, so the app reads the `.mdb` with **Microsoft.Jet.OLEDB.4.0**, which comes with Windows (the connection string itself is encrypted). The manual asks for "Office 2000 or above with Excel and Access", but the exe has no Office/Excel interop references, so Office is probably not needed.
- The exe is **CLR 2.0** (needs .NET Framework 3.5 enabled on Windows 10/11) and is built **AnyCPU** (CorFlags ILONLY only, no 32BITREQ) with no manifest. On 64-bit Windows it would run as a 64-bit process, and Jet 4.0 has no 64-bit version, so it would fail to open the database. Options: 32-bit Windows 10 (runs unmodified), or a 32-bit launcher stub that loads the exe on 64-bit Windows. Patching the CorFlags is risky because of the HASP envelope.
- The bundled dongle runtime (`dog_windows_3148630.dll`, vendor ID 3148630) supports HID "driverless" Sentinel HL keys. An older HASP HL needs the Sentinel LDK Run-time installed.
- The COM port list only offers COM1–COM8. The app writes the `.mdb` and `txt\` logs next to the exe, so install it in a writable folder (e.g. `C:\TN\`).
- The project copy of `TNDatabase.mdb` is corrupt, so copy the live one from the Win7 PC.

### Tooling recipe (macOS)

```sh
# .NET decompile (ilspycmd 8.2 targets net6; roll forward to the dotnet 8 SDK)
bash dotnet-install.sh --channel 8.0 --install-dir <dir>/dotnet
DOTNET_ROOT=<dir>/dotnet PATH=<dir>/dotnet:$PATH dotnet tool install ilspycmd --version 8.2.0.7535 --tool-path <dir>/ilspy
DOTNET_ROLL_FORWARD=Major <dir>/ilspy/ilspycmd -p -o <out> TN_1.1.5.7/TN_1.1.5.7.exe

# Ghidra headless (needs JDK 21)
JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home \
  /opt/homebrew/Cellar/ghidra/12.1.2/libexec/support/analyzeHeadless <proj> TN -import <exe>
```

- To read the `.mdb`, use Jackcess 4.0.5 + jackcess-encrypt 4.0.2 + bcprov + commons-lang3 + commons-logging with `CryptCodecProvider`. The Python `access-parser` and mdbtools do not handle the encoding.
- Read the logs as GB18030. Each frame line looks like `<timestamp> W|R <hex bytes>`.

## System architecture

The PC uses **one serial port**. The oven has an external **RS-232 DE9** connector. Inside the enclosure, a HEXIN RS-232↔RS-485 converter turns it into the RS-485 bus (see "Hardware → RS-485 converter"). The PC side is RS-232: a native COM port or a USB-RS-232 adapter (shows as COM3 in 2017–2026 logs; COM1/COM4 earlier). The bus connects to:

1. **Zone control cards**: one per heater zone. Each card runs its own PID loop. 2400 baud, 8N1.
2. **Profile thermocouple modules**: the same protocol and baud rate as the zone cards. These are the 4 cards on the small backplane, wired to the front "Temp test port" (see "Hardware").
3. **VFDs (inverters)**: the software supports an upper blower, a lower blower and the conveyor, at 9600 baud. **On this oven only the conveyor VFD exists**: a Delta VFD-L, **Modbus ASCII slave 1, 9600 7N2** (confirmed by capture). All blowers are wired directly to mains (see "Hardware").

How the shared bus works:

- The app runs the port at 2400 for the cards.
- Before a VFD command, it reopens the same port at 9600 (newer versions use 9600 7-bit, 2-stop framing), sends the command, then goes straight back to 2400. The methods are `xiuGBaudRate9600/2400`, and every switch is logged as a `com:COMx, b_rate:...` line.
- Address ranges don't overlap (cards 0x33–0x3E, sensors 0x47–0x4A, VFD ASCII slave 1; the older RTU VFD setup used 0x20–0x22). Devices at the other baud rate see garbage that fails the CRC/LRC check, and they ignore it.
- No zone polling happens during a VFD exchange.
- The `seriolPortSetting` table has two rows (COM1/9600, COM4/2400), but the logs never show two ports in use at the same time. **The VFD and the cards are on the same bus** (confirmed: one tap at the HEXIN terminal sees both).

The software is supervisory. It sends setpoints and PID parameters, turns heating on and off, polls temperatures, and draws curves.

## Hardware (enclosure inspection, 2026-10-12)

Photos are in `Resources/`. `2026-10-12 14.54.36.png` and `14.54.56.png` show the two sides of one card. `2026-10-11 17.31.59.jpg` shows the small backplane, and `17.32.02.jpg` shows the large backplane.

### Control card

All 16 cards look identical. Each card plugs into a card-edge slot (10 gold fingers). A 5-wire flying lead from the card plugs into a 5-pin header on the backplane, next to the slot.

| Part | Marking | Notes |
|---|---|---|
| MCU | Megawin **MA807AD44**, `1427GGCBA`, `CBR371.00B` | 8051 family with ADC. Date code 2014 wk 27. `CBR371.00B` is probably a firmware or product ID. No crystal is fitted (the HC-49 footprint is empty), so it probably uses the internal oscillator. |
| RS-485 | **MAX485** | Half duplex. It is next to 2 × EL817 and the solder pads of the 5-wire lead. |
| TC input | LM358 ("358") + 1N4148 | Analog front end. The diode is probably for cold-junction sensing **(inferred)**. Some footprints (`100/NO`, `100/RO`, `5.1K/NO`, `5m1/5k1`) look like build options for other sensor types. |
| Timer | NXP 7555CD | Probably a watchdog or an output timer **(inferred)**. |
| Isolation | 5 × EL817 + 9013 drivers | 2 near the MAX485, 2 near the card edge, 1 on the heater output. |
| Heater output | `SSR`/`SCR` jumper, MOC3061 footprint ("3061") | The card can drive an SSR, or a triac through a zero-cross optotriac. The cards seen have the jumper on SSR and no MOC3061 fitted. |
| Power | 78L05 | 5 V logic from a higher backplane rail. |
| LEDs | AL1, AL2, OUT, ERROR | These match registers 0x1006, 0x1008 and 0x1002. |
| Not fitted | 3 × TLP521 ("521"), 3 × 510 Ω, HC-49 crystal | Options. |
| 4-pin header | Not fitted, next to the MCU | Probably the ISP port. You may be able to read the firmware here if read-lock is off. |
| PCB | `DZ-FT010 2008-8` (back) | Board design from 2008-08. |

**Card power (measured):** V1 and V2 are both **12 VDC**, and **V1− and V2− are connected** (common ground). Both rails are **0 V until the green illuminated "Start" button is pressed**. So the cards (and the RS-485 bus devices on them) are unpowered, and cannot answer, until Start is pressed. The SSR drive returns to V1− (see "Heater SSRs"). Because the grounds are common at the backplane, the supplies are not isolated from each other. What the EL817 optocouplers isolate is not clear (perhaps the thermocouple front end on the card). It is not known whether V1 and V2 come from one 12 V supply or two.

### Backplanes

Both backplanes are "TORCH" boards of the same family. Each card slot has a large 2-way screw terminal above it. Both boards have 2 × HUI KE **HK3FF-DC9V-SHG** relays (9 V coil, 10 A contacts) near the AL1/AL2/220 terminals. These are probably the alarm relays **(inferred)**.

Bottom terminal strip silkscreen (read from the small board): `AL2, AL1, 220…, 485+, 485−, V1+, V1−, ?, COM2, G1…G6, V2+, V2−`. The wires hide part of the silkscreen.

| | Small backplane | Large backplane |
|---|---|---|
| Board marking | `V1.1.0-1FF0B` | `V1.0.1-1D85D` |
| Slots / fitted | 6 / 4 | 12 / 12 |
| Top screw terminals | Pairs of wires on the fitted slots (one red/green pair, the others black) | Pairs of thick wires |
| Bottom wires | 485+, 485−, V1+, V1−, V2+, V2− | L317, L316, L314, 485+, 485−, V1+, V1−, G1–G12, **V2−, V2+** |
| G outputs wired | **None** | G1–G12 |
| AL/220 terminals wired | No | Yes (L317, L316, L314, probably on AL2/AL1/220) |

Interpretation:

- **Top screw terminals = thermocouple inputs**, one for each card. Buzzed out: card-edge finger 1 (top) goes to the **right** screw terminal above the slot, and finger 2 goes to the **left** one.
- **Temp test port** (photo `Resources/2026-10-12 15.46.24.jpg`): an external panel with 4 × miniature type K sockets (CHROM +, ALUMEL −), numbered 1–4 from left to right (the number is marked on the internal cable). Buzzed out: socket N **−** goes to the **right** screw terminal of card N on the small backplane. This confirms the small backplane = profile sensors T1–T4, in slot order. Right terminal / finger 1 = **TC−**, and left terminal / finger 2 = **TC+** (probably the same on the zone cards). Socket **+** goes to the **left** screw terminal (TC+), but it does not trigger the continuity beeper. Socket 4 + to card 4 left terminal measures **about 11 Ω**. Chromel has about 2.5× the resistivity of alumel, so this is expected for the + leg of a type K extension lead. It is not a fault.
- **G1–G12 = SSR drive outputs** to the heater SSRs (GOLD SAP4025D, 3–32 VDC input; see "Heater SSRs"). G11 → zone 11 SSR IN+ is confirmed by wire tag and continuity, so G*n* → zone *n* is very likely for all of them. The SSR return is **V1−** (confirmed), not COM2. What COM2 does is not known.
- **The 4-card backplane holds the profile sensor cards T1–T4 (addresses 71–74)**, not VFD controllers. Its G terminals and alarm terminals have no wires, so these cards only measure. Confirmed by the address scan (Session 8): only 51–62 and 71–74 answer on the card side.
- L317/L316/L314 are machine wire numbers. They probably go from the alarm relays to a signal tower, a buzzer or a heater contactor, switched at 220 V **(inferred)**.
- **V2 polarity (confirmed):** the large board's silkscreen reads V2−, V2+, and the small board's reads V2+, V2−. The wire tags match the silkscreen on both boards. The difference is in the board layout, not a wiring fault.

### Power supplies and relays

Photos `Resources/2026-10-12 16.28.10.jpg` and `16.28.18.jpg`, taken looking along the enclosure.

- **3 enclosed (perforated-cover) DC power supplies** can be seen along the enclosure. The make, ratings and outputs have not been read yet. V1 and V2 are 12 V. A third rail, **V3**, exists (see below), and its voltage is not known.
- **3 × Schneider RXM plug-in relays** on a short DIN rail, each in a screw socket. They are **not** contactors. Coil **230 VAC**. The socket terminals are numbered 12/22/32/42, 14/24/34/44 and 1/2/3/4, so these are **4-pole changeover (4PDT)** relays, probably RXM4AB2P7 **(inferred)**. A short red jumper links terminals between relays.
- Wire tags seen on the relay sockets: **V3−**, **N3** (neutral), **L316**, and one that reads like "Z07" or "207" (unclear).
- **L316 matches a wire on the large backplane's AL/220 terminals.** So the backplane's HK3FF alarm relays (or whatever drives L314/L316/L317) probably switch 230 V onto these Schneider relay coils, with N3 as the return **(inferred)**.
- More wire tags seen in later photos: **L312**, **207**, and one that reads like "L004" (part hidden).

Observed behaviour (photos `Resources/2026-10-12 16.48.58.jpg` and `16.49.50.jpg`; the relay LED and flag show the state). Relays are numbered 1–3 from the power-supply end:

| State | Relay 1 | Relay 2 | Relay 3 | PSU nearest relay 1 |
|---|---|---|---|---|
| Power on (mains) | off | off | off | off |
| After **Start** | **on** | off | off | **on** (green LED) |
| After **Stop** | off | **on** | off | off |

- **Relay 1 = run latch.** Start energises it, and it switches on the nearest PSU (by its AC input or its output, not known). That is almost certainly the 12 V supply for **V1/V2**, which only appear after Start. Stop drops relay 1.
- **Relay 2 is energised in the stopped state after a run.** It does **not** time out (it stayed on for several minutes). So it is a "stopped" latch, not a timed cool-down. What its contacts switch is not known.

Behaviour with **no PC connected** to the RS-485 (2026-10-12), so this is the oven's own hard-wired logic:

- **Cooling blowers run continuously from mains power-on**, before Start and after Stop. They are not under software or relay-1 control.
- **The conveyor does not move**, before or after Start. This is consistent with the Delta VFD-L set to **REMOTE**: the conveyor needs an RS-485 run command and frequency from the PC.
- The **stack light** on top of the machine shows **steady green** through power-on, Start and Stop. Green probably means "powered" or "no alarm". The other lamps (and any buzzer) are probably driven through the alarm relays / L314, L316, L317 **(inferred)**.
- **The hot-air circulation blowers also run continuously whenever the oven has power**, even with the **E-stop pressed**. They are not controlled by the software, the relays or the E-stop. This is probably deliberate, to keep air moving over the heaters and to prevent heater or chamber overheating **(inferred)**. So the software's "upper/lower blower" VFD functions (0x20/0x21) are not used on this oven.
- **Relay 3** did not change state during Start/Stop. It is perhaps driven by the alarm outputs (L314/L316/L317) **(inferred)**.
- V3− is on a relay contact, so a relay also switches a DC rail (V3) on its negative side. Which relay that is has not been traced.

### Heater layout (chamber)

Photos `Resources/2026-10-12 17.05.01.jpg` (bottom, under the mesh belt) and `17.05.05.jpg` (lid open, top).

- Heaters are **ceramic infrared emitter plates** marked **220/230V 250W** (white) and **220/230V 125W** (cream). They run line-to-neutral on the 3-phase supply.
- **Zone map: see the table below** (confirmed by heat tests, 2026-11-03).
- **Bottom: 7 columns** across the belt. Each column has 3 plates (250 W, 125 W, 250 W = about 625 W) and **one thermocouple probe** (a rod in front of the plate nearest the viewer).
- **Top (lid): 4 visible columns**, built the same way, each with one thermocouple probe. Beside them, at the exit end, is a **perforated stainless plate** covering the same length as the last 3 bottom columns (B5–B7). It is **top heater zone 9, a convection zone**: a fan draws air up through the holes, over the heater, and out at the trailing edge by the exit curtain (confirmed 2026-11-03).
- So 11 heater columns with thermocouples are visible, against 12 zone cards and 12 SSRs.
- **Conveyor direction: left → right, seen from the front** (confirmed). In `17.05.01.jpg` the photo is taken from the front with the lid hinged at the back. So the **entry is on the left** (the same end as the Temp test port), and the **perforated plate in the lid is at the exit end**, after the 4 top columns. ~~An exit-end perforated plate is most likely the top cooling section.~~ **Wrong: the perforated plate is the 5th top heater zone, zone 9 (confirmed 2026-11-03).** It is a **convection zone**: the fan behind it (heard running whenever the oven has power) draws air **up through the holes** in the plate, over the heater, and blows it out hot at the **trailing edge, next to the exit curtain**. The plate itself stays fairly cool. **The plate is longer than the other top columns: it covers the same length as the last 3 bottom columns (B5–B7).** If so, it is not a hidden heater zone, and the 5th "top" SSR group zone is still not accounted for. **But the vendor manual's spec table says "Heater No. 12pcs (5 up / 7 down)"**, so a 5th top heater does exist. It may be under the perforated plate. Seen from the front, the bottom columns are numbered B1 (entry) … B7 (exit), and the top columns T1 … T4 from the entry end.

**Zone → position (confirmed 2026-11-03).** Diagram: [media/zone-positions.svg](media/zone-positions.svg) (drawn 2026-11-16 from the user's sketch `Resources/zone-positions.jpg`, which matches this table). Each zone was heated alone to SV 60 with `controller/phase1.py heat N` (zone 1 running as the heater-contactor enable), and the column that warmed was found by hand. Logs: `controller/logs/heat-zN-*.csv`. Seen from the front, entry on the left:

| | Entry → exit | | | | | | |
|---|---|---|---|---|---|---|---|
| **Top** | T1 = **Z1** | T2 = **Z3** | T3 = **Z5** | T4 = **Z7** | **Z9**: convection zone behind the perforated plate, over B5–B7 | | |
| **Bottom** | B1 = **Z2** | B2 = **Z4** | B3 = **Z6** | B4 = **Z8** | B5 = **Z10** | B6 = **Z11** | B7 = **Z12** |

- Zones 1–8 alternate top/bottom along the oven. Zone 9 is the 5th top heater: a fan draws air up through the plate's holes, over the heater, and out hot at the trailing edge by the exit curtain. Zones 10–12 are the last three bottom columns, so **zone 11 is a bottom zone**. This breaks the software's "odd = top, even = bottom" assumption, and explains why zone 11's SSR is in the bottom group.
- The SSR groups match the sides exactly: group 1 (zones 1, 3, 5, 7, 9) = top, group 2 (zones 2, 4, 6, 8, 10, 11, 12) = bottom.
- Each zone's own thermocouple rose when that zone heated, so every card's thermocouple is in its own zone (zone 9's is in its airflow).

### Heater SSRs

Photo `Resources/2026-10-12 15.54.17.jpg`, taken through a small hole in the enclosure. Access needs extensive disassembly. Two SSRs are visible, mounted on a heatsink, with clear covers labelled "heating zone 11" and "heating zone 12" (zone 11 confirmed in `Resources/2026-10-12 16.29.33.jpg`).

A second panel (`Resources/2026-10-12 16.47.52.jpg`) shows 5 more SSRs of the same type, labelled **heating zone 9, 7, 5, 3, 1** (from left to right). These are the odd (top) zones. The **other group** (the panel with zones 11/12; `Resources/2026-10-12 17.17.09.jpg`) holds 7 SSRs, labelled **2, 4, 6, 8, 10, 11, 12** (from right to left in that view). So all 12 zone SSRs are accounted for: 5 in one group (1, 3, 5, 7, 9) and 7 in the other (the even zones plus **11**). Zone 11 (odd, so top) is grouped with the bottom zones, probably only because of space or wiring. The physical grouping does not match a strict top/bottom split. Load-side wire tags (terminals 1/2, heavy red high-temperature wire):

| Zone | Load wire tags |
|---|---|
| 1 | L103, L104 |
| 3 | L107, L108 |
| 5 | L111, L112 |
| 7 | L205, L206 |
| 9 | L318, L319 |

**The oven has a 3-phase supply (confirmed 2026-10-12).** The first digit of the wire tag probably gives the phase (L1/L2/L3): zones 1/3/5 on L1, zone 7 on L2, zone 9 on L3. So the heater zones are spread across the phases **(phase-per-tag inferred)**. The L3xx wires on the backplanes' AL/220 terminals (L314, L316, L317) and on the relays (L312) are then probably on phase L3. **Safety:** adjacent SSRs can have about 400 V between them. One input wire on the zone 3 SSR is tagged **V1−**, which matches the zone 11 finding.


- Make/model: **GOLD SAP4025D**, from Jiangsu Gute Electric Control Technology Co. (江苏固特电气控制技术有限公司, `www.sst.com.cn`).
- Ratings printed on the case: load **40–480 VAC**, input **3–32 VDC** ("D" = DC control). Single phase, 25 A (from the model number).
- Terminals: 1, 2 = load (AC). **3 = IN+**, **4 = IN−**. A red/black twisted pair on spade terminals goes to the input.
- **Confirmed:** the wire on the zone 11 SSR's + input (terminal 3) is tagged **"G11"** and buzzes out to G11 on the large backplane. So **G*n* → SSR IN+ of heating zone *n***, and the card output sources current into the SSR. **Confirmed:** SSR IN− (terminal 4) goes to **V1−**. So the G outputs are referenced to V1 (12 V), and the drive voltage is probably up to 12 V (within the 3–32 V input range).
- Load: heavy red high-temperature wire.
- Whether these are zero-cross or random-turn-on is not confirmed. Check the GOLD datasheet. With the card jumper on SSR, the card most likely does time-proportional on/off drive **(inferred)**.

### RS-485 converter

Photo `Resources/2026-10-12 15.53.55.jpg`. The external DE9 connector on the oven is part of a **HEXIN "Interface Converters"** RS-232↔RS-485 dongle (the label reads only `S/N:HEXIN`, no model). Its RS-485 end plugs into a small green adapter PCB with a 3-way blue screw terminal. One black wire is on the top terminal (probably GND). Each of the other two terminals (probably 485+ and 485−) has 2 wires in a ferrule, so the bus branches here, probably to the two backplanes and the VFD.

**(Inferred)** HEXIN dongles of this shape are usually passive, port-powered converters with automatic direction control:
- They take power from the PC's RS-232 control lines, so a replacement host should hold DTR/RTS asserted.
- The transmitter turns on automatically while data is being sent, so no RTS direction control is needed. The baud changes between 2400 and 9600 are therefore handled transparently.
- The 8-byte "R" lines in the logs may be the converter echoing the transmitted frame back (local echo), not responses from the cards. The RS-485 side shows no echo (captures), so any echo happens in the converter on the RS-232 side **(inferred)**.

### VFD

One **Delta VFD-L** was found (photos `Resources/2026-10-12 15.34.00.jpg`, `15.34.07.jpg`, `15.35.02.jpg`). It is the panel-mount version with switches and a knob, not a keypad. The front shows FWD/REV and STOP/RUN slide switches, a speed knob (Low–High), POWER and ALARM LEDs, and an ACC/DEC trimpot (0–30 s). A label on it reads `60 / 100W 230V 1 PHASE`. A 100 W motor suggests this is the **conveyor** drive **(inferred)**.

DIP switch (behind the cover). Positions are read from the photo:

| Switch | Options | Set to |
|---|---|---|
| 1 | X1 / X2 | X1 |
| 2 | 60HZ / 50HZ (?) | 60HZ |
| 3 | REV EN / REV DIS | REV EN |
| 4 | LO TQUE / HI | LO TQUE |
| 5 | HI THM / LO | HI THM |
| 6 | PANEL / EXT | PANEL |
| 7 | LOCAL / REMOTE | **REMOTE** |

The back has the terminals ⏚, L/L1, N/L2 (230 V single-phase in), U/T1, V/T2, W/T3 (motor out), a green control terminal block, and an **RS485 modular jack** (RJ11 style). Only 2 wires (brown, green) are crimped into the jack.

- REMOTE hands run/stop to RS-485: **the front STOP/RUN slide switch does nothing in REMOTE mode** (tried by the user, 2026-11-04). So the switch cannot stop the belt during a run, and cannot be used to test the controller's conveyor fault. It is not known whether PANEL (sw 6) still affects the frequency source in REMOTE mode.
**From the VFD-L user manual** (`Resources/Delta-VFD-L-Series-Users-Manual.pdf`). This is the keypad version's manual. It does not describe the switch panel (the DIP switch, LOCAL/REMOTE) fitted here.

- **Comms factory defaults:** Pr 9-00 address = **1**, Pr 9-01 baud = **9600**, Pr 9-04 protocol = **Modbus ASCII 7,N,2**. These match the newer logs' 9600 / 7 data / 2 stop framing and the code literal `01062001` (ASCII frame `:01062001…`, slave 1, write 0x2001). **Confirmed by capture (Sessions 3, 9, 10): slave 1, ASCII, 9600 7N2**, its factory comms settings. The switch panel gives no way to change them. The 0x20–0x22 RTU addresses in the 2015–2016 logs are not this drive's current settings.
- Other protocol options (Pr 9-04): ASCII 7E1/7O1/8N2/8E1/8O1, and RTU 8N2/8E1/8O1. There is **no 8N1** option.
- Pr 9-02 comm fault = "warn and keep operating" (default). Pr 9-03 Modbus watchdog = disabled (default). So **if the host stops talking, the conveyor keeps running** at its last speed.
- On the keypad version, RS-485 control needs Pr 2-00 = d4 (frequency from RS-485) and Pr 2-01 = d3/d4 (run command from RS-485). On this unit, the REMOTE DIP switch probably selects the same **(inferred)**.
- **Registers:**
  - `2000H` command: bits 0–1 = 01 stop, 10 run, 11 jog+run. Bits 4–5 = 01 FWD, 10 REV, 11 change direction. So the logged values 1 = stop and 2 = run match.
  - `2001H` frequency command in 0.01 Hz.
  - `2002H` bit 0 = external fault, bit 1 = reset.
  - `2100H` error code (0 = none, 1 oc, 2 ov, 3 oH, 5 oL1, 6 EF, 14 Lv, …).
  - `2101H` status (run/stop/dir bits; bit 8 = freq from comms, bit 10 = command from comms).
  - `2102H` freq command, `2103H` output freq, `2104H` output current (A), `2105H` DC bus V, `2106H` output V.
  - Parameters are at `ggnnH` (e.g. Pr 4-01 = 0401H). Read them with 03H one at a time.
- Exceptions: the function code has its top bit set (e.g. 86H). Codes appear as "CExx" on the keypad.
- **RJ-11 jack pinout:** 1 = +EV, 2 = GND, 3 = SG−, 4 = SG+. The manual draws the pins numbered 6…1, so the orientation is ambiguous. Check it with a meter. Only 2 wires are fitted here (presumably SG+/SG−).
- Drive size: 100 W = identity code 2, rated current 0.8 A (Pr 0-00/0-01). The exact model number is not in this manual's model lists.
- **This is the only VFD on the oven** (the conveyor). All blowers are hard-wired to mains. The 2015–2016 logs show RTU writes to 0x20, 0x21 and 0x22. Those may be from a different configuration or model preset, because the software writes to all three whether or not they exist. The 2017–2026 logs (7-bit/2-stop framing) record only the baud switches, not the VFD frames. The bus captures show the current set-up: ASCII slave 1.

## Zone control card protocol

- **Modbus RTU**, 2400 baud, 8N1, RS-485. The CRC is standard Modbus CRC16 (`ClassCRC` has the `auchCRCHi/Lo` tables). About 1M logged frames all have valid CRCs.
- The frame struct `serialPortCommand` is `adr, order(func), regHi, regLo, dataHi, dataLo, crcHi, crcLo`.
- Function codes in use: `03` (read holding registers) and `06` (write single register).
- **Addresses** are decimal in the UI and in the DB `ADDR` column:
  - Zones 1–12: 51–62 (0x33–0x3E).
  - Profile sensors T1–T4: 71–74 (0x47–0x4A).
  - Older logs also show address 50 (0x32).
- The software's UI assumes 6 top (odd) and 6 bottom (even) zones, but this oven has **5 top and 7 bottom heaters**: zone 11 is a bottom zone (confirmed; see the zone map under "Heater layout"). The software supports up to 16 zones.

### Register map

The registers are spaced 2 apart. **A multi-register read returns one word per parameter, with word k coming from register start + 2k** (confirmed 2026-10-28: `03 1000 x3` returns PV, OUT, SV). So the count is the number of parameters, and the address works like a byte offset. Older card firmware uses the same layout at base `0x0000` (seen in 2015 logs).

| Reg | Name | Notes / typical value |
|---|---|---|
| 0x1000 | PV | Measured temperature in whole °C (unsigned word, no decimal). Polled with count 3, about every 5 s per zone. The reply is standard Modbus `adr 03 06 PV OUT SV crc`, e.g. `33 03 06 00 0B 00 64 00 B4 88 7D` = PV 11, OUT 100, SV 180. |
| 0x1002 | OUT | **Live heater output in %** (0–100), as the manual says ("current output power"). It varies 0–100 while the card regulates (Session 10), and reads 100 when the oven is cold and far below SV. Treat it as read-only. **It is the PID's calculated output and keeps changing after heat-off** (2026-11-03), so it does not show whether the card is actually heating. |
| 0x1004 | SV | Setpoint in °C, 140–260 seen |
| 0x1006 | AL1 | Alarm 1, 400. The PC also writes 0 here when it forces a zone off. |
| 0x1008 | AL2 | Heating alarm control. The manual says 400 = heat, 0 = no heat, default 0. The PC writes 400 to the "Heating Area" card (zone 1 by default; see System Parameter Setting) at "start of heating", and 0 at "stop". This probably switches that card's relay output to show or enable heating **(inferred)**. |
| 0x100A | SC | Sensor correction, 0 |
| 0x100C | **P** | 30 |
| 0x100E | **I** | 250 |
| 0x1010 | **D** | 50 |
| 0x1012 | XL | Temperature control slope (from the manual), default 1000 |
| 0x1014 | ADDR | Card address. "Start Scanning" reads `03 1014 x2` at **every address 0–255**, about 0.2 s each, about 52 s in all (confirmed). "Modify Address" writes it. |
| 0x1016 | ? | Unknown, reads **100 on every card** (seen as the second word of the ADDR read). Possibly LCK or a scale limit **(inferred)**. |
| 0x1022 | Command | `0x99` = heat ON (run), `0xCC` = heat OFF (stop), `0x03` = self-tune (**inferred**; it follows the SelfTuning button). **Write-only:** the cards do not answer `03 1022` (2026-11-03), so heat on/off cannot be read back. |

The DB also has an `LCK` column, a parameter lock with no register seen in the logs. The manual says LCK is a password that stops the card's menu from being changed. It also lists lower and upper scale limits of 0–400 ("do not modify"), so the cards have more parameters than the ones in this table.

**Write acknowledge is non-standard:** a card answers a `06` write with only 6 bytes, `adr 06 regHi regLo crcLo crcHi`, with the CRC over those 4 bytes (e.g. `3E 06 10 06 60 0F`). Standard Modbus would echo all 8 bytes. A generic Modbus library will reject this as a short or invalid reply, so the replacement needs its own framing.

Example frames:

```
33 06 10 04 00 DC C9 40   zone1 SV = 220
33 06 10 22 00 99 E9 78   zone1 heat on
33 06 10 22 00 CC 29 47   zone1 heat off
33 03 10 00 00 03 05 19   read zone1 PV block
```

### Logged command sequences

- **"The start of heating"**: writes `33 06 1008 = 400`, then `1022 = 0x99` to all cards. Confirmed live (Session 10): the **stack light changes from green to orange** at this point, so AL2 on the "Heating Area" card (zone 1) drives the orange "heating" lamp.
- **"Stop heating"**: writes `1008 = 0` on the first card, then `1022 = 0xCC` to all cards, then `1006 = 400` to all cards (Session 10). The stack light goes back to green.
- **"writer Data"** (Write Data) only writes SV (`1004`) to each card. The UI will not do this while heating or inspection is running.
- **"Began to patrol"** (Start Inspection): loops over the cards reading `03 1000 x3`, one card about every 420 ms (a 12-zone round about every 5 s). In older logs, for a disabled or over-temperature zone it also writes `1006 = 0` and `1022 = 0xCC` on every poll, and when the zone recovers it re-enables it with `1006 = 400` and `1022 = 0x99`. **This re-enable logic also fires after Stop Heating** (Session 10): it turns zones back on as they cool below SV. See the safety bug under "Live bus captures".
- **Enable checkbox** on a zone: untick sends `1022 = 0xCC`, re-tick sends `1022 = 0x99`.

## Temperature control and PID

- **The PID runs on each card's firmware.** P, I and D are just parameters the PC writes. In a 2 h 40 min run (`txt/20221209.txt`), SV was written only 12 times, all at the start. After that the traffic is only PV polling and on/off commands.
- The PC adds an **on/off over-temperature cutoff**. Inputs are `tempQu{heatTemp, baojingTemp}` and the DB fields `超温报警` (over-temp alarm threshold, 10–80) and `报警温区`. Screen colours: yellow = warning, red = "Stop Heating" (cut). **In the live test (Session 10) it did not trigger** with a zone 30+ °C over SV for 3 minutes, so its condition is unknown and it cannot be relied on.
- Self-tuning happens on the card (`ControlParameterDataForm.adjustmentPID`; it probably writes 0x1022 = 0x03).
- Default values for every zone: P=30, I=250, D=50, XL=1000, AL1=400, OUT=100.

## Vendor manual findings

From `Resources/Instruction manual V1.0.1.0.pdf` (Beijing Torch Co., Ltd), text and screenshots. Chapters 7–10 are general reflow theory with generic diagrams (plenum, cooling, conveyor) and nothing R350-specific.

- **Specs:** 12 heaters (5 top, 7 bottom). Single-phase 220 V 50 Hz is standard, and 3-phase 380 V is a custom option, so this oven is the custom build. Max 10 kW, average 2 kW. Belt 350 mm wide, max PCB width 330 mm, chamber height 35 mm. Belt speed 120–4500 mm/min. Warm-up takes 40–60 min. Control accuracy 5 °C.
- **System Parameter Setting form (screenshot):** Port COM1, 2400, parity None, 8 data bits, 1 stop bit, **Timeout 3 s**, **Alarm 6 °C**, Communication RS485, **Heating Area: TempZone1**, **Alarm Area: TempZone2**. So the software assigns two special roles to zone cards, and both are configurable: the "heating" card (zone 1, which gets AL2 = 400/0 at start/stop of heating) and the "alarm" card (zone 2). The 6 °C is probably the over-temperature margin before an alarm **(inferred)**. The logs never show an alarm-specific write to zone 2 (its only AL2 writes are from the parameter form's write-all), so how the alarm card is driven is not known. Possibly its AL2 relay output switches the buzzer / red lamp when the PC flags over-temperature **(inferred)**. The text says "temperature controlled heating zones 1 and alarm".
- **Troubleshooting:** "Buzzer or red lights without over-temperature alarm" → the AL2 value on the card is wrong. Scan, read it, and set it to 0. This confirms that the AL2 output drives the buzzer and the stack light's red lamp.
- **Self-tuning:** it runs on the card and takes 30–40 minutes per zone. All zones should start below 45 °C, with the normal project written to the cards. **Losing power during tuning can make the card "lose its internal program"**, so be careful with anything that sends `0x1022 = 0x03`.
- **Address change procedure:** remove all cards and fit only the card to change. Use "Start Scan" to read its current address (e.g. 0), then select the new zone and click "Modify Address". This confirms that a scan reads register 0x1014 from one card at a time.
- **Delayed shutdown:** runs a cool-down so the oven can exhaust its heat before it turns off (typically 30 min). The maintenance photo caption lists an "off time delay relay", a "circuit control switch", single-phase breakers for each heating zone, and the zone SSRs. The delay relay may be one of the Schneider relays or a separate timer **(inferred)**.
- **Conveyor fault "Inverter communication error":** check the comm port, the line and the **DIP switch**. This is consistent with the VFD being under RS-485 control (REMOTE).
- **Operating sequence (4.2):** power on, reset the E-stop, press green Start, then connect the PC and dongle. In the software: System settings → Open → Read Engineering (project) → Write Data → set the conveyor speed → Start Transport, Start Heating, Start Inspection. **Shutdown:** stop the software, press the oven's **red "delay stop" button**, turn off the PC, "wait for the automatic delay until the belt stops running", then switch off the main breaker. The manual also says the shutdown cool-down must be run with transport on, so that the chain doesn't overheat. So the Stop button starts a hardware off-delay. This probably explains relay 2 (energised after Stop and still on after several minutes), which is probably the off-delay stage, with the belt/fans running until it times out **(inferred)**. Note that the conveyor did not move after Stop with no PC connected, so on this oven the belt may need the PC. Time the full delay to check.
- **Maintenance photo (5.1.6)** shows a different (probably single-phase) build: 4 × **ZYS48 digital timer relays** ("off time delay relay"), a CHINT "circuit control switch" (contactor/breaker), a row of about 12 single-pole DIN breakers (**one per heating zone**), a terminal strip and an enclosed PSU. The SSR photo shows SSRs with Chinese zone labels. This oven uses Schneider RXM relays instead, so its delay logic may be built differently.
- **Main screen (screenshot):** Control parameters F (Hz) → T table: 4 → 30.25, 5 → 22.48, 6 → 17.65, 7 → 14.32, 8 → 11.68, 9 → 7.25, 10 → 3.29. The column is labelled "T (S)", but the values are minutes (4 Hz = 30.25 min = 1815 s, which matches `TimeP` 4 → 1815). The 9 and 10 Hz values don't fit `TimeP` (10 → 360 s), so these are probably example values. Control Properties: T 0–40 min, F 0–60 Hz.
- **Control card parameter form (screenshot):** zone 1 example: OUT 100, SV 235, AL1 400, AL2 0, SC 0, **P 10, I 100, D 50, XL 950**, ADDR 51. Other zones' SVs: 235/235/235/220/200/200/220/200/280. The PID values differ from the DB defaults (30/250/50/1000), so the values are tuned for each oven. Max SV is 400 °C.
- **Software:** the installer is "TN-CH-EN1.0.0.1". Login fields: machine model (R350), user name (e.g. `torch1`), user ID (`01`) and password. User levels: Admin, User, Operator.
- **Communication not working:** possible causes include E-stop not reset, Start not pressed (the cards are unpowered until Start), "control board internal parameters disorder", poor ground, and interference.

## VFD / inverter protocol

- **Current set-up (confirmed by capture): Modbus ASCII, 9600 7N2, slave 1.** The drive answers each write with an echo of the frame about 1.5 ms after the request. Start Transport sends `:010620000002D7` (2000H = 2, run), then `:010620010220B6` (2001H = 5.44 Hz). Sometimes 2001H = 1 (0.01 Hz) is sent first. It got no reply before the oven's Start was pressed (probably unpowered, **inferred**).
- History: slaves 0x20–0x22 (RTU 8N1) in the 2015–2016 logs. The 2014 DB `变频器设定` table lists addresses 40, 41 and 42 (upper blower, lower blower, conveyor), with max 60 Hz.
- **Delta registers** (a Delta VFD-L is fitted; see "Hardware → VFD"): `0x2000` = command (1 = stop, 2 = run), and `0x2001` = frequency in 0.01 Hz (e.g. `0BB8` = 30.00 Hz).
- 2015–2016 logs use 8N1 RTU. Newer logs switch the port to **7 data bits, 2 stop bits** before talking to the inverter, which is **Modbus ASCII 7N2, the Delta VFD-L factory default** (confirmed from the manual; see "Hardware → VFD"). The code has the literal `01062001` (slave 1, write freq). ASCII frames are not in the vendor logs, but they are in the bus captures.
- The VFDs are on the same COM port as the cards. The app switches the baud rate to talk to them (see "System architecture").
- Conveyor calibration tables:
  - `TimeP`: frequency in Hz to dwell time (4→1815 … 10→360).
  - `变频器数据`: frequency in Hz to speed (about 2.9 units per Hz).
  - The UI sets the conveyor by T (0–40 min) and computes F (0–60 Hz). Seen: T 20 → F 5.51 Hz.

## Application features (from the UI)

- Temperature tab: zones with SV/PV, an on/off toggle, an enable checkbox and a bar graph for each.
- Console: open/close port, start/stop heating, inspection (patrol), transportation (conveyor), and a serial data viewer.
- Control card parameter form: read, write, save, online/disconnect, scan and modify address, self-tuning.
- Sensor inspection / Curve tab: 1–4 thermocouple channels with per-channel correction, time axis of 1200/2400/3600 s, curve analysis (P1/P2/K), and save/print of the image or `.txt`.
- Projects (recipes): `工程记录` stores Speed plus Temp1–16. Also stored: users (admin/user, passwords in plaintext in the DB) and operating records.
- Freq/time setup, blower frequency setup, and delayed shutdown (by time or temperature; it calls `ExitWindowsEx`).
- zh-CN/en-US UI (`ZH_EN` table).
- Model presets: SR330, TR340C, SR350, TN360C, SR370, TN380C, R6, R8. Each model has its own `温区控制设定N` table.

## Database schema (savePicture copy)

**Saved profiles (read 2026-11-16 with Jackcess from the 2014 `savePicture` copy; the main `TNDatabase.mdb` is still all zeros after the header, mtime 2025-09-24):**

- `工程记录` (projects) has 5 rows, all 2014 factory test entries, none usable: `r350` (101–118 °C, zone 5 = 1033, a typo), `admin` (125–180), `355` (mixed 105–205), `122` and `123` (both TN360C, 111–132). Speed 10–25.
- Every per-model table `温区控制设定3…8, 23` holds the same vendor default template: SV 235/235/235/220/200/200/220/200/280/280/265/265 for zones 1–12 (the manual's example screenshot uses the same values), sensor cards 375, PID 30/250/50. It assumes odd/even zones are top/bottom pairs of one column, which is wrong for this oven (Z9 is the top convection zone over B5–B7). Z9/Z10 = 280 is at our SV cap.
- `operatingRecords` (141 rows, 2014) name only projects `122`/blank. The previous owner's projects (2014–2026) were in the live database, which is lost.


`温区控制设定3..8, 23` (per-model zone parameters: TempName, SV, AL1, AL2, SC, P, I, D, XL, ADDR, OUT, LCK) · `温区控制设定` · `seriolPortSetting` · `变频器设定` · `变频器数据` · `TimeP` · `工程记录` · `operatingRecords` · `User` / `用户` · `RecordOfLanding` · `SensorColor` · `ZH_EN` · `采样数据`

## Open questions

- ~~Response format of `03 1000 x3`~~: **resolved 2026-10-28** by the bus capture (PV, output %, SV; see the register map). A broken thermocouple on a **sensor** card shows OUT = 0 and PV ≈ 1360 (2026-11-03); still open: the same on a **zone** card, and why zone 1 read 11 °C when the others read 16–22 °C at room temperature (SC = 0, so not the offset; it read normally when hot).
- What the sensor cards' third word (375) means, and what register 0x1016 (100 on every card) is.
- The exact meaning of `0x1022 = 0x03`, and how the XL "slope" parameter acts. What the AL2 relay outputs of the "Heating Area" card (zone 1) and the "Alarm Area" card (zone 2) drive (L314/L316/L317, the Schneider relays, the stack light?), and how the PC triggers the alarm card. How long the Stop-button off-delay lasts, and what it keeps running. The 30-minute idle shutdown (2026-11-03): what implements it (a timer relay held off by the heater contactor?).
- The card model. The hardware is now identified (see "Hardware"). Searching for `CBR371` / `DZ-FT010` may find a datasheet for the module.
- The rest of the card-edge pinout (finger 1 = TC−, finger 2 = TC+, confirmed on the T1–T4 cards), the 5-wire lead pinout, whether V1 and V2 come from one supply or two (both 12 V, common ground, switched on by "Start"), what switches them, and the purpose of COM2.
- The 3 power supplies (make, output voltages, which feeds V1/V2/V3), what V3 powers, and what each Schneider relay switches. Relay 1 = run latch (confirmed). What relay 2 (energised after Stop, does not time out) switches, and what drives relay 3 (L314/L316/L317?).
- ~~Zone number → physical heater column~~ **resolved 2026-11-03** (see the zone map under "Heater layout").
- Whether the L1xx/L2xx/L3xx wire tags mean phases (3-phase is confirmed), and the full zone → phase map.
- The HEXIN converter model, the pinout of its 3-way terminal, and where each bus branch goes.
- The exact Delta VFD-L model number and the orientation of the RJ-11 pinout. (Slave 1, ASCII 9600 7N2 is confirmed.)
- Whether the firmware can be read through the 4-pin ISP header.

## Live bus captures (2026-10-28)

### Method

- **Software port monitors on the Win7 PC do not work.** HHD needs a paid licence. With **Eltima Serial Port Monitor** running (even monitor-only, attached after the TN software opened COM3), every TN command failed with a COM3 error. Sysinternals Portmon is untried. So the captures use a **passive hardware tap on the RS-485 bus**. The session procedure is in [capture-checklist.md](capture-checklist.md).
- **Decoder:** [tools/decode_capture.py](tools/decode_capture.py) runs a software UART on the exported signal at 2400 8N1, 9600 7N2 and 9600 8N1, so the baud switching is handled from one capture. It checks Modbus RTU CRC / ASCII LRC, and labels zones, registers and commands. It pairs requests with replies (latency, missing replies), understands the cards' 6-byte write ack, and reports clean 2400 byte runs that are not valid frames as UNPARSED. For card 03 replies it labels word k as register start + 2k. Verified on the real captures.
- **Hardware:** an original 8-channel Saleae Logic (digital only, all channels always recorded, fixed threshold) and an **auto-direction MAX485 RS-485–TTL module**: TX tied to VCC so it can never transmit, no termination resistor, powered from 5 V, RX → Saleae channel 0, GND → Saleae GND. The module's A/B/GND go to the HEXIN converter's 3-way terminal. The tap does not disturb the TN software's comms.
- **Logic 2 settings** (saved in `R350 Capture/R350 bus setup.sal`): 1 MS/s, Timer mode 7200 s, 3 GB buffer, trim and glitch filter off. Two Async Serial analysers on channel 0: "Cards 2400" (2400 8N1, hex) and "VFD 9600" (9600, 7 bits, 2 stop bits, ASCII). The channel data inside `.sal` files is Saleae's internal format, so export CSV for the decoder.
- **Decode:** `python3 tools/decode_capture.py "R350 Capture/Session N.csv" --column "Channel 0" [--csv out.csv] > out.txt`. The summary (frame counts, latencies, missing replies, register operations) goes to stderr. Use `--start HH:MM:SS` for wall-clock times when the export has no ISO8601 timestamps. The `.sal` file's `meta.json` has `captureStartTime` (Unix ms) if the wall-clock start is needed.
- **Remember to press the oven's green Start** before a capture, or the cards are unpowered (Session 3).

### Sessions

- **First live capture, `R350 Capture/Session 3` (2026-10-28 17:20, about 50 s, Start Transport then Start Inspection):**
  - **Hardware tap:** an auto-direction MAX485 module (TX tied to VCC, no termination, 5 V) on the HEXIN terminal works. TN comms are unaffected.
  - **VFD confirmed:** slave 1, **Modbus ASCII 9600 7N2**. It replies with an echo of each write about 2 ms after the request. "Start Transport" sends `:010620000002D7` (2000H = 2, run), then `:010620010220B6` (2001H = 0x0220 = 5.44 Hz).
  - **The zone cards did not reply at all.** All 12 were polled with `03 1000 x3` (one card about every 420 ms, a full round about every 5 s), and nothing followed any request. The cause: the oven's green **Start** had not been pressed, so the cards were unpowered.
  - In the TN software, Start Inspection is disabled until Start Transport has been clicked.
- **Second capture, `R350 Capture/Session 5` (2026-10-28, about 28 s, Start pressed, Inspection running):** all 12 cards replied to every poll, 1.6–31 ms after the request (average 15 ms). Values at room temperature, cold oven:

  | Zone | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
  |---|---|---|---|---|---|---|---|---|---|---|---|---|
  | PV °C | 11 | 20 | 16 | 16 | 17 | 18 | 18 | 18 | 18 | 22 | 18 | 21 |
  | OUT | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 |
  | SV °C | 180 | 180 | 175 | 175 | 170 | 170 | 170 | 170 | 160 | 160 | 255 | 260 |
- **Third capture, `R350 Capture/Session 8` (2026-10-28 18:0x, about 100 s): card parameter Read (zones 1, 2, 12), then Start Scanning.**
  - **"Read" in the parameter window** reads each parameter separately as `03 <reg> x2`, for OUT, SV, AL1, AL2, SC, P, I, D, XL and ADDR (0x1002–0x1014). It does not read PV. Each reply also carries the next register.
  - **The scan found exactly 16 devices**: zones 51–62 and sensors 71–74, each returning its own address. No other devices answered at 0–255. So the VFD is not on the RTU side at 2400.
  - **PID values are tuned per card, and very different:**

    | Zone | OUT | SV | AL1 | AL2 | SC | P | I | D | XL | 0x1016 |
    |---|---|---|---|---|---|---|---|---|---|---|
    | 1 | 100 | 180 | 400 | 0 | 0 | 100 | 500 | 75 | 950 | 100 |
    | 2 | 100 | 180 | 400 | 0 | 0 | 5 | 50 | 10 | 1150 | 100 |
    | 12 | 100 | 260 | 400 | 0 | 0 | 25 | 359 | 71 | 1050 | 100 |

  - Zone 1's SC is 0, so the SC offset does not explain its low reading (11 °C against 16–22 °C).
  - A VFD frequency write (10.00 Hz) happened about 100 s in, probably on return to the main window.
- **Session 9: changing the conveyor speed crashes the Win7 PC's serial adapter** (2026-10-28, repeated several times). Windows reports "A device attached to the system is not functioning" (`ERROR_GEN_FAILURE`), the TN software then throws an exception, and only a Windows reboot recovers it. This is probably the USB-RS232 adapter driver failing on the switch to 9600 7N2 or the fast reconfiguring (counterfeit Prolific PL2303 chips are known for this) **(inferred; adapter chip not yet checked)**. Start Transport alone worked (Session 3). **`R350 Capture/Session 9` caught two of the crashes:** (1) the VFD run command went out and was answered, and then the frequency write that normally follows about 0.2 s later never appeared; (2) after a good run + 5.44 Hz, the T change sent nothing at all, and the bus stayed silent for the remaining 6 minutes (no 2400 polling either). No malformed or cut-off frames were ever sent, and the VFD answered every command it received in about 1.5 ms. **So the failure is inside the PC, on the port reconfiguration between VFD commands, before any bytes are sent.** The oven, the VFD and the bus are not at fault. Seen in the UI: T = 20 min gives F = 5.51 Hz (it was 10 Hz before). **For the replacement:** use an adapter that handles 7-bit / 2-stop framing and fast baud changes reliably (e.g. FTDI), and test the 2400 ↔ 9600 7N2 switching early.
- **Fourth capture, `R350 Capture/Session 10` (2026-10-28, about 32 min): Write Data (all SV = 150), Start Heating, Start Inspection, zone 5 checkbox, profile sensor T1, over-temperature test, shutdown.** Times below are seconds from the capture start.
  - **Heat-up:** zones went from about 20 °C to 150 °C in about 10 minutes (heating started at 287 s, and most zones were at 150 by about 900 s). Peak overshoot was about +11 °C (zone 11 at 161 °C). After that the zones held 150 ± 6 °C with OUT varying 0–100 %.
  - **Zone 5 enable checkbox:** unticking sends `0xCC` (heat off) and re-ticking sends `0x99` (heat on), about 3 s apart. The big ON/OFF "switch" is only an indicator.
  - **Profile sensor T1 (address 71):** polled with the same `03 1000 x3`, one read per 5.4 s round while SensorInspection runs. PV read 21 °C, rising to 24 °C when touched. Its third word reads 375, meaning unknown (no setpoint on a sensor card); OUT reads 100.
  - **The over-temperature test did nothing.** Zone 3 was set to SV 120 while at 152–154 °C, a 30+ °C excess, for about 3 minutes. The PC sent no cutoff (`1006 = 0` / `0xCC`), wrote nothing to the alarm card, and the stack light did not change. So the PC over-temperature cutoff seen in older logs did not trigger here. Its threshold or condition is not known (perhaps it compares against the project SV, not the card SV, or uses the DB `超温报警` value).
  - **⚠ Vendor software bug: zones turn themselves back on after Stop Heating.** At about 1694 s, Stop Heating sent heat-off to all 12 zones, and the stack light went green. But the inspection loop kept polling, and over the next 45 s it sent **heat ON (`0x99`) again to zones 2, 5, 12, 9, 8 and 4**, each as soon as its PV dropped below SV (PV 147–149 with SV 150). These are exactly the zones seen still heating. No later heat-off was sent. The cards stopped answering at about 1853 s, when card power was removed. So in the vendor software, **Stop Heating is not safe while Inspection is running**: always click Stop Inspection first, or press the oven's red Stop. The replacement must never re-enable a zone after a stop command.
  - **VFD:** a run + 5.44 Hz at 98 s got **no replies** (the drive was probably unpowered because the oven Start had not yet been pressed **(inferred)**). At 301 s the software sent 2001H = 1 (0.01 Hz), then run, then 5.44 Hz, all acknowledged.
  - **UI interlocks:** setpoints cannot be written while heating or inspection is running. Stop Heating is disabled while Inspection runs (but see the bug above).

### Our own runs: Phase 0 and Phase 1 (2026-11-03)

- **First snapshot with `controller/probe.py`** through the FTDI FT232R on the oven's DE9 (HEXIN in place, vendor PC unplugged). All 16 cards and the VFD answered, and every frame was valid. **The adapter does not echo** its own bytes. The 2400 8N1 → 9600 7N2 → 2400 switching worked.
- Zone SVs were still the Session 10 values (150, zone 3 = 120). Zone 1 again read low (12 °C against 16–21 °C).
- **Sensor cards T2–T4 read PV ≈ 1360 with OUT = 0**, and T1 (probe fitted) read 22 °C with OUT = 100. Only socket 1 had a probe in it (confirmed by the user), so **an open thermocouple on a sensor card shows as PV ≈ 1360 and OUT = 0**. Not yet seen on a zone card.
- VFD: status 2101H = 0x0500 (frequency and command from comms, stopped), Fcmd 5.44 Hz (left from the vendor run), DC bus 325 V, error 0.
- **10-minute reliability run (Phase 0 done test): passed.** `probe.py --monitor 600 --log controller/probe-run.csv`, probes in all four sockets. 230 rounds, 3796 requests (16 cards per round, VFD every 2nd round, plus the echo check), **0 no reply, 0 bad frames**. Latency (request sent to the end of the reply) 37–85 ms, average 63 ms. One round (16 cards + VFD) takes about 2.6 s. Zone PVs were steady (cold oven).
- **Socket → address confirmed:** warming the probes one at a time in socket order 1 → 4 raised T1, T2, T3, T4 in that order (to 37–40 °C).
- **Open thermocouple, live:** T2 unplugged at 12:43:40. OUT went to 0 on the first read, and PV read 1025, 1276, 1349, 1357, 1359 over about 10 s. On reconnect, OUT went back to 100 at once and PV fell 188 → 62 → 26 → 21 over about 8 s. So **the card filters PV (a lag of a few seconds)**, and **OUT = 0 is the immediate open-input flag** on a sensor card.
- **The oven dropped out of the started state by itself** (2026-11-03): after the 10-minute run, the green Start lamp went out and every device (cards, sensors, VFD) stopped answering. Nobody touched the controls or the power, and no write had been sent (probe.py is read-only). It happened between 12:45:33 (last good reading) and about 13:00; Start had been pressed at about 12:30–12:34. **Timed (read-only watcher, Z1 every 1 s, VFD every 10 s):** Start pressed at about 13:04, first reply 13:06:07, last reply **13:34:10**, so **about 30 minutes** after Start, which fits the first drop too. Nothing changed on the bus before the drop (Z1 13 °C, VFD stopped, no errors). So the oven has a **30-minute timer that ends the started state** when the oven is idle. The manual's delayed shutdown is "typically 30 min" and its maintenance photo shows ZYS48 timer relays. It is an idle shutdown, held off while the heater contactor is in (see below).
- **First writes from our code (Phase 1, `phase1.py`, 2026-11-03):** heat-off (`1022 = 0xCC`) to all 12 zones, all acknowledged with the 6-byte ack. `03 1022` gets no reply (write-only). **Zone 1 AL2 = 400 (read back OK) with all cards stopped did not turn the stack light orange.** In Session 10 the vendor sent AL2 = 400 and then heat-on to all cards, and the light went orange. So the AL2 output probably only acts while the card is running, perhaps as a low alarm (active when PV < AL2, suppressed when stopped) **(inferred)**. Start pressed 13:40 with AL2 = 400 and no heat: **the oven still dropped out at about 14:10**, so the AL2 setting alone does not hold the started state. At this drop-out **the stack light went out completely** (with no PC it stays green through power-on, Start and Stop), so the timed drop-out is more than a normal Stop. The exit-end bottom cooling blowers kept running, so mains power stays on. A fan can be heard in the lid at the exit end, behind the right-hand grill (the perforated plate), venting through the port in the top of the cover. (This fan turned out to be the hot-air fan of top zone 9, not a cooling fan; see "Heater layout".)
- **First heat test (`phase1.py heat 1 --sv 60 --minutes 35`, Start pressed 14:30):** **zone 1 = top column T1** (top, entry end), found by feel. **The stack light went orange** at heat-on (AL2 = 400 already set), which confirms the AL2 output acts only while the card runs. Also a test of whether heat-on holds off the 30-minute drop-out (due about 15:00). Lid open at about 45°. Zone 2 rose from 23 to 32 °C during the test, so zone 2 is probably **bottom column B1**, under T1 **(inferred)**.
  - **Result (log `controller/logs/heat-z1-20261103-1431.csv`):** heat on 14:31:07, off 15:06:10 (acked). **The oven was still started at 15:07, past the 30-minute mark, so heat-on (or the active AL2 lamp output) holds off the idle drop-out.** Zone 1 reached 60 °C in about 14 min, peaked at 63, then held 60–61. No missed replies in 36 min.
  - Rise of the other zones (background drift 0–3 °C): Z2 +11, Z3 +10, Z4 +9, Z6 +7; Z5, Z7–Z12 0–3. So likely T1 = Z1, B1 = Z2, T2 = Z3, B2 = Z4, B3 = Z6: zones numbered from the entry, odd = top, even = bottom, at least for the first columns **(inferred; per-zone tests to confirm)**.
  - **OUT (0x1002) is the PID's calculated output, not proof of drive:** after heat-off, zone 1's OUT kept varying 36–52 % while PV held at 59–61 °C. So OUT cannot be used to tell whether a card is heating. **Heat-off confirmed:** the stack light was green again a couple of minutes after heat-off, and zone 1's PV fell from 60 to 23 °C within a few minutes (thermocouple in air near the plate, lid open).
  - The oven then dropped out some time between about 15:08 and 15:49 (not observed; consistent with heat-off + 30 min = 15:36).
- **Zone 2 heat test, alone (zone 1 off):** the zone 2 SSR LED came on, but PV stayed at 24 °C and no heat could be felt. Zone 2 heated normally under the vendor software in Session 10. Hypothesis: **zone 1's AL2 output (the "Heating Area" card, active only while zone 1 runs with AL2 = 400) enables the heater mains** (e.g. through a Schneider relay or contactor), as well as the orange lamp. The vendor always sets AL2 on zone 1 and runs every card **(inferred; testing with `phase1.py heat N --enable-z1`, which runs zone 1 at SV 5 so its output is active but it does not heat)**. If true, zone 1 AL2 / heat-off is also a master heater cut-off, which matters for the safety design.
- **Confirmed: zone 1's AL2 output switches the heater contactor.** Rerun with `--enable-z1`: at `Z1 RUN` the stack light went orange and **a contactor clunked in** inside the machine, and then the **bottom column B1 warmed: zone 2 = B1**. So the heater mains is only on while zone 1 runs with AL2 = 400 (output active). Without it the zone SSRs switch but nothing heats. The orange lamp = heater contactor on. Consequences for the replacement: (1) **master cut-off: confirmed** (see the cut-off test below): heat-off to zone 1 drops mains to every heater, even while another card is still commanding heat; (2) zone 1's card is a single point of failure for heating; (3) the contactor coil circuit is a candidate for the Phase 5 hardware watchdog; (4) if AL2 is a low alarm (active while PV < AL2), the contactor would also drop if zone 1 itself reached 400 °C **(inferred)**. Which contactor, and how its coil is wired (L314/L316/L317, Schneider relays?), is not traced.
- **The 30-minute timer is an idle shutdown (timed 2026-11-03):** zone 2 test with `--enable-z1`: contactor dropped at heat-off **16:04:57**, bus silent at **16:34:06** (29 min later), although Start had been pressed before 15:49. So the oven ends the started state (Start lamp and stack light off, blowers keep running) after **about 30 minutes without the heater contactor in**. The countdown starts at Start and starts again whenever the contactor drops. It fits every drop-out seen: 12:30–34 Start → gone by about 13:00; 13:04 → 13:34:10; 13:40 (AL2 only, contactor never in) → about 14:10; zone 1 heat-off 15:06 → gone before 15:49. For the replacement: while it heats the oven stays on; after 30 min idle, Start must be pressed again.
- **Occasional missed replies while heating (2026-11-03):** 0 in the cold 10-minute run (3,795 reads) and in the zone 1, 2, 4–8 tests; 1 in the zone 3 test (Z5) and 5 in the 5-minute zone 9 test (all Z10). Each was a single poll; the next succeeded. Probably electrical noise from the contactor / SSR switching on the RS-485 bus **(inferred)**. The replacement's comms-loss rule must use retries and tolerate single misses. A reliability run with heating on is still needed.
- **Master cut-off test (`phase1.py heat 2 --cutoff-after 120`, log `controller/logs/heat-z2-20261103-1957.csv`): passed.** Zone 2 heating with zone 1 as the enable, then at 19:59:25 heat-off to **zone 1 only**. The contactor clunked out and the stack light went green. **Zone 2's SSR LED stayed on** (its card still driving the SSR input from the 12 V side) but the heater lost mains: PV had been rising about 1 °C per 8 s (23 → 32), carried on to 39 over the next 70 s from heat stored in the ceramic plate, then stayed flat at 37–39 for the last 2 minutes (it would have reached about 50 if still powered). So heat-off to zone 1 cuts heater mains for every zone. Expect about a minute of residual PV rise after any stop.
- **Conveyor under our control (`phase1.py vfd run --hz 5` / `vfd stop`, 2026-11-03):** both writes acked (Delta echo). After Run: status 2101H = 0x0503 (running), command 5.00 Hz, output 0.50 Hz (ramping, ACC trimpot). After Stop: 0x0501 (decelerating), output 3.72 Hz. **Belt runs left to right (entry → exit)** with the drive's FWD/REV switch as set. Error 0, DC bus 325 V. Current read 9 (shown as 0.9 A, above the 0.8 A rating), so the 2104H scale may be 0.01 A **(to check with a clamp meter)**.
- **First oven runs of `ovenctl.py` (2026-11-04, MacBook, FTDI):** `status` and `off` worked (all heat-offs acked, zone 1 first, then Z1 AL2 = 0). A 2-minute all-zone check at SV 100 (`logs/run-20261104-1945.csv`) gave the expected sequence (heat-off, SVs written and read back, Z1 AL2 = 400, heat-on to all, contactor in, stack light orange; then heat-off, contactor out, light green) and 0 missed replies.
- **Reliability run with heating (2026-11-04, `ovenctl.py heat --sv 100 --zones all --minutes 30`, log `controller/logs/run-20261104-1951.csv`): passed.** Lid closed, belt stopped, T1–T4 without probes (open, which is only logged). Heat-on 19:51:38, heat-off 20:21:41, all acked. **744 polls per device (16 cards) plus 149 VFD reads: 0 missed, 0 failed, 0 bad frames**; latency 19–86 ms, mean 63 ms; one poll round about 2.4 s. So yesterday's single misses are rare; the comms-loss defaults stay (see safety rule 3 in [replacement-plan.md](replacement-plan.md)). Zones started at 40–77 °C (warm from the 2-minute check) and reached 100 °C in 2–7 min (Z9 fastest, Z12 slowest). Peak overshoot +11 °C (Z11 111, Z8 110); during the hold several zones sat a few degrees above SV (Z1 104–107, Z3 103–108, others 96–104), probably cross-heating from neighbours with the lid closed **(inferred)**. The `bus` line counts one request more than ok/no-reply/bad: the adapter echo check at start-up, not a miss.
- **Conveyor oven test (2026-11-04, `ovenctl.py heat --sv 100 --zones all --minutes 10 --belt-cool 60`, log `controller/logs/run-20261104-2038.csv`): passed.** Belt run commanded at 20:39:02 (output already ramping, 0.50 Hz), card set-up and heat-on followed (heat-on 20:39:07); every VFD read while heating showed running at 5.00 Hz, error 0. Heat-off 20:49:09; the belt ran on and was stopped at 21:11:59 (the user saw the belt stop), "every zone below 60 °C (hottest 59 °C)", 23 min after heat-off and before the idle shutdown, **with the lid opened part way through to speed up cooling**. **Cooling with the lid closed is slow, about 1 °C per minute near 100 °C** (Z3 102 → 95 → 88 at 5, 10, 15 min after heat-off), so after a real profile the 30-minute idle shutdown, not the temperature, will normally end the belt cool-down (the vendor's delayed shutdown is also "typically 30 min"). Keeping the oven on longer would need the heater contactor in, which defeats the master cut-off, so that is not done. Comms: 739 polls per device, 5 single misses (Z2 1, Z5 2, Z9 1, Z10 1), all retried OK; **all 5 were bad frames, not missing replies** (the first bad frames seen from our code). Since this run each miss is logged with its error (`miss: …` rows in the CSV) to show when they happen and what the bytes were.
- **Pi comms check (`pi-check.md`), 2026-12-21: passed.** Raspberry Pi 5 (4 GB), Raspberry Pi OS Trixie (Debian 13), Python 3.13.5, the test Pi `opentorch-test` with the code in `/opt/opentorch`; the FTDI adapter as `/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_BH0109DI-if00-port0` (ttyUSB0); ModemManager inactive. Snapshot: adapter echo no; all 16 cards and the VFD answered; SV 100 on all zones and the PID table unchanged; Z1 low again (16 °C, the others 19–25); T1–T4 open (about 1360, OUT 0); VFD stopped, command 5.00 Hz, error 0, DC bus 320 V. **10-minute reliability run: 240 rounds, 3961 requests, 3960 ok (the other is the echo check), 0 no reply, 0 bad frames, failures per device none, VFD 0; latency 38.4 / 77.0 / 103.5 ms** (the Mac: 37 / 63 / 85; the longer average is probably the Linux FTDI driver's 16 ms `latency_timer`, which could be set to 1 ms; a round still takes about 2.5 s). Heat test `phase1.py heat 2 --sv 60 --minutes 2`: stack light orange and contactor in at Z1 RUN, Z2 27 → 39 °C, `Z2 HEAT OFF (acked)`, contactor out, light green. Conveyor: `vfd run --hz 5` acked (status 0x0503, output 0.50 Hz ramping), `vfd stop` acked (0x0501, decelerating), belt ran and stopped. Logs: `controller/logs/pi-probe-run.csv` and `controller/logs/pi-heat-z2.csv`.
- **First session through `opentorchd` on the oven (2026-12-21, test Pi, `install.sh --test-device` without `--simulated`): passed.** First, opentorchd could not open the FTDI port (`Permission denied`): on Trixie another udev rule (probably libftdi1's) gives FTDI tty devices the group `plugdev`, and opentorchd is only in `dialout`. Fixed with `deploy/udev/70-opentorch-serial.rules` (group `dialout`, installed by `install.sh`). The service then followed the oven: the idle shutdown at 10:17:46 gave IDLE → OFF ("no device answers", no fault, no session); Start at 13:32:03 gave OFF → IDLE and heat-off to all zones within 2 s. Session `ovenctl.py heat --sv 100 --zones all --minutes 5` as a client of the service (log `/var/lib/opentorch/logs/session-20261221-133922.csv` on the Pi): heat-off, belt run (5 Hz), SVs written and read back, Z1 AL2 = 400, heat-on 13:39:31; time up and heat-off acked 13:44:34; belt stopped at 14:00:09 with every zone below 80 °C (lid opened near the end). **8 misses in about 21 minutes, all single and retried, no fault:** 1 while heating, 7 while cooling with the contactor out and the belt running: 3 no reply (Z2, Z6, Z12), 3 CRC errors (Z3, Z7, T2) and 2 replies with a wrong address (Z6 0x38 read as 0x30, Z12 0x3E read as 0x3C: one bit each). So they are bit errors on the bus, and they come while the belt runs: 0 in the cold runs with the belt stopped (Mac and Pi) and in the 30-minute heat run with the belt stopped (2026-11-04), 5 bad frames in the 2026-11-04 conveyor run. Probably noise from the VFD's output on the RS-485 bus **(inferred)**. About 0.1 % of reads; the comms-loss rule (3 failed polls of 2 reads) has a wide margin, but Z12 lost both reads of one poll. Worth a look at the bus wiring (screen, termination, route past the VFD) later.
- **Test Pi at home, 2026-12-22 (simulated oven unless stated):**
  - **White kiosk screen at boot without the oven.** opentorchd exited without the USB adapter and systemd restarted it every 5 s; Chromium started by hand drew the page. Since then opentorchd starts in OFF without the adapter (`Bus(missing_ok=True)`) and opens the port when it is plugged in; with that, and `kiosk-setup.sh oven` (scale 1.5), the kiosk came up at boot. Cause probably the restarts **(inferred: three changes at once)**. **Seen again 2026-12-23 (at work, simulated, overlay off), and this time the cause was confirmed: the clock jump at the network time sync.** The Pi booted with the time 00:40, and the kiosk started Chromium at 00:40:17. At 09:26:42 timesyncd made its first sync, and the clock jumped about 8 h 46 min. Straight after the jump, two Chromium child processes quit ("15 seconds with no connection") and its network service crashed. The main process kept running, so the page stayed white. opentorchd and the UI were fine. `pkill -x chromium` over SSH (the kiosk loop restarted it) brought up the dashboard. The 2026-12-22 white screen was perhaps the same cause. Fix in `deploy/opentorch-kiosk`: wait up to 60 s for `NTPSynchronized`, and restart Chromium once at a later sync (pushed and pulled on the Pi 2026-12-23: after a reboot the kiosk came up with the UI. Its log: start 12:27:33, UI answers 12:27:34, "the clock is synchronised" 12:32:36, then Chromium: the wait is at most 60 s, so the boot clock was about 5 min slow and the sync made it jump during the wait, before Chromium started, which is the case the fix is for). opentorchd uses only `time.monotonic()` (checked), so a clock jump does not affect its timers or the heartbeat. Why the boot time was 00:40 with the overlay off is not known; the RTC battery would prevent it. **2026-12-24: white screen again, with no clock jump while Chromium ran, so the jump was probably not the cause.** Boot at about 11:14 (the journal showed "23-Dec 22:56", the time saved at the last shutdown), sync 11:15:10 during the kiosk's wait, Chromium start 11:15:11. The browser process logged nothing from 11:15:27 to 11:16:03, then "Network service crashed" at 11:16:05 and D-Bus failures (no ScreenSaver service, no `portal.Registry`). Hypothesis: a D-Bus call that blocked the browser for its 25 s timeout, so its child processes gave up after 15 s **(inferred)**. 45 minutes later: no Chromium process restarted, renderers at 0 % CPU, and `ovenctl.py status` showed "Open UIs: 0", so the page was dead, not only its display. Memory and the kernel log were fine. Fix in `deploy/opentorch-kiosk`: restart Chromium if "Network service crashed" comes in the first 3 minutes (at most 3 times a boot), and `--remote-debugging-port=9222` (127.0.0.1) for DevTools through an SSH tunnel (`deploy/README.md`, "6. Kiosk"). Committed `7074a97`, on the Pi since 2026-12-24 (not yet seen to fire). Still open: the cause (try `xdg-desktop-portal`, or check the start-up gap in the log).
  - **Read-only root (README step 7): passed.** `raspi-config` overlay on, boot partition write-protected. **By default overlayroot also overlaid the data stick** (`/var/lib/opentorch` was an overlay on tmpfs: every session would have been lost at boot); fixed with `overlayroot=tmpfs:recurse=0` in `/boot/firmware/cmdline.txt` (README 7.3). A session log survived a reboot; a marker file in the home folder did not.
  - **Power cut in IDLE: passed** (root `ro`, the stick mounted r/w without recovery). **Finding: the clock.** The time saved at shutdown is lost with the overlay, and the RTC has no battery, so the Pi booted with an old time (opentorchd's start logged at 17:26, before a session at 17:33) until the network time sync.
  - **Power cut 20 s into a session: the file system was fine (journal recovered), but the session's CSV log and JSON record were both empty (0 bytes)** (ext4 delayed allocation, 30 s writeback). Fixed: the record is fsynced before its rename and the folder after it, event rows are fsynced, and `deploy/sysctl/90-opentorch-writeback.conf` writes the rest within about 5 s. **Repeated after the fix: passed** (cut 31 s in: every event row kept, readings up to 2 s before the cut, the record complete with `heat_off_s` null). The Logs page shows such a session as "Cut short".
  - **Update procedure (README "Update"): works,** with one hand step: `raspi-config` does not remove `overlayroot=tmpfs:recurse=0` from `cmdline.txt` when it turns the overlay off.
- PID parameters of all 12 zones (P / I / D / XL); OUT 100, AL1 400, AL2 0, SC 0 and 0x1016 = 100 on every card:

  | Zone | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
  |---|---|---|---|---|---|---|---|---|---|---|---|---|
  | P | 100 | 5 | 100 | 20 | 100 | 20 | 30 | 30 | 30 | 30 | 35 | 25 |
  | I | 500 | 50 | 500 | 50 | 300 | 150 | 250 | 90 | 250 | 250 | 69 | 359 |
  | D | 75 | 10 | 50 | 11 | 50 | 60 | 50 | 18 | 50 | 50 | 13 | 71 |
  | XL | 950 | 1150 | 900 | 1100 | 900 | 1050 | 1000 | 1000 | 900 | 1000 | 950 | 1050 |

## Vendor software quirks (for running it safely)

- **The TN software is unstable around the COM port.** If you click **Open** on the console and then **Online** in the Control card parameter window, it reports that the port is in use, throws an exception and crashes (Windows needs a restart). Going the other way fails the same way. **Workaround:** use the parameter window (Online) only in a session where Open was not clicked, and do the console work (Open, transport, heating, inspection) in a separate session. The console and the parameter window apparently each open their own SerialPort on the same COM port.
- **Changing the conveyor speed crashes it** (see Session 9 above). Click Start Transport once and do not change T or F in that session.
- **Start Inspection** is disabled until **Start Transport** has been clicked.
- **Setpoints** can only be written (Write Data, on the StatusAndParameters tab) while heating and inspection are stopped.
- **To stop safely:** click **Stop Inspection before Stop Heating**, or press the oven's red Stop. Stop Heating with Inspection running lets the patrol loop turn zones back on.
- **ExitDelay / delayed shutdown** calls the Windows shutdown function. The PC is shared with the pick-and-place machine, so do not use it.
- The **Control card parameter setting** window is opened from the **TheMachineSet** menu and needs an admin login (the `torch2` user has the admin class; the Admin account is in `R350 Screenshots/User details.PNG`). It is a separate window, not the "Control parameters" box on the main screen.
- The big ON/OFF "switches" on the zone tiles are only indicators; the checkbox switches the zone.

## Next steps

The replacement controller work is in [replacement-plan.md](replacement-plan.md): Phases 0 and 1 are done; next is conveyor control in the supervisor (see "Start here"). The hardware tasks below are still open; several can be done with `phase1.py` instead of the vendor software.

### 1. Bus captures

Done for everything the replacement needs (see "Live bus captures"). Not captured: SelfTuning (`0x1022 = 0x03`), the card parameter Write, Modify Address, and the over-temperature alarm path (it did not trigger). These are low priority.

### 2. Map zones to physical heaters

**Done 2026-11-03** with `phase1.py` heat tests (see the zone map under "Heater layout"). Optional: buzz the thermocouples to the backplane slots to record column → card slot.

### 3. Finish the wiring survey

Kit: a meter. Do this with the power off unless a step says otherwise.

- **Power supplies:** read the label on each of the 3 PSUs. Find which one feeds V1, V2 and V3, and what V3 powers. Check V1+ to V2+ for continuity.
- **Relays:** find what each Schneider relay's contacts switch. What does relay 2 (energised after Stop, stays on) drive? What drives relay 3? Do L314/L316/L317 come from the backplane alarm relays?
- **COM2** on the backplanes: what is it connected to?
- **Phase map:** read the load wire tags on SSR group 2 (zones 2, 4, 6, 8, 10, 11, 12). Confirm by measurement that L1xx/L2xx/L3xx mean phases (same phase reads about 0 V, different phases about 400 V).
- **Card pinout:** buzz the rest of the 10 card-edge fingers and the 5-pin flying-lead header against the bottom terminal strip (485±, V1±, V2±, G*n*, AL1/AL2/220).
- **VFD RJ-11:** check which pins the brown/green wires use (SG+/SG−), and the pin orientation.
- **HEXIN 3-way terminal:** check that it is GND/485+/485−, and trace where each branch goes.

### 4. Desk research (no oven needed)

- Search for the card IDs `CBR371` and `DZ-FT010` (a datasheet could explain 0x1016, XL, LCK, the scale limits and self-tune).
- Find the exact model of the switch-panel Delta VFD-L (100 W, 230 V 1-phase), and a manual that covers the LOCAL/REMOTE and PANEL/EXT DIP switches.
- GOLD SAP4025D datasheet: zero-cross or random turn-on?

### 5. Later / optional

- Try to read the card firmware through the 4-pin ISP header (Megawin MA807AD44). Check first whether it is read-locked.
