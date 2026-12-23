# R350 replacement controller: plan

**Status:** plan agreed 2026-10-28. **Phase 0 done (2026-11-03):** `controller/probe.py` through an FTDI FT232R on the oven DE9 read all 16 cards and the VFD for 10 minutes with zero missed replies and zero bad frames (results under "Our own runs: Phase 0 and Phase 1" in `CLAUDE.md`). **Phase 1 mostly done (2026-11-03)** with `controller/phase1.py`: writes and the 6-byte ack confirmed, zone → heater map recorded, zone 1 confirmed as the heater-contactor enable and master cut-off, the 30-minute idle shutdown explained, conveyor run/stop confirmed. **Phase 1 done (2026-11-04):** 30-minute reliability run with all 12 zones heating to SV 100 through `ovenctl.py`: 12,131 replies, 0 missed, 0 bad frames. **Phases 2/3 started (2026-11-03):** `oven/devices.py`, `oven/supervisor.py` (safety rules 1, 2, 3 and 9 below) and the `ovenctl.py` CLI, first used on the oven 2026-11-04 (the reliability run). Rule 10 (conveyor runs while the oven is hot) written and passed on the oven 2026-11-04. **Platform decided 2026-11-24:** Raspberry Pi with a browser UI; the UI takes its look from the Testomatic projects (see "Controller platform" and "UI design"). **Architecture changed 2026-12-13:** the supervisor is a separate process (`opentorchd`) with a command line, the UI connects to it through a local socket, and a UI heartbeat stops an unattended session (safety rule 11). The UI is a Django app that works as a satellite of Register, like a Testomatic tester (see "UI design" and "Register integration").
**Goal:** replace the vendor "TN Series Reflow Control Systems" software (see `vendor-software-issues.md` for why) with an in-house controller on a Raspberry Pi with a 10" touchscreen mounted at the oven.
**Protocol reference:** `CLAUDE.md` (register map, frame formats, capture results).

## Architecture

Decided 2026-12-13 (it replaces the single-process FastAPI design of 2026-10-28; see "Why the supervisor is a separate process").

```
┌──────────────────────────── Raspberry Pi ──────────────────────────────┐
│  Chromium kiosk (touchscreen) ─┐                                       │
│  Browser on the LAN ───────────┼─ HTTP + SSE ─► opentorch-ui           │
│                                │                (Django, ASGI, systemd)│
│                                │                 • Register login      │
│                                │                 • profile cache       │
│                                │                 • session upload queue│
│  ovenctl (CLI) ───────┐        │                       │               │
│                       ▼        ▼                       ▼               │
│              /run/opentorch/supervisor.sock  (JSON lines)              │
│                       │                                                │
│              opentorchd (supervisor, systemd)                          │
│               • supervisor: state machine, safety, heartbeat           │
│               • devices: ZoneCard, SensorCard, Vfd                     │
│               • bus: owns the serial port                              │
│               • session logs (CSV) on local disk                       │
└───────────────────────┼────────────────────────────────────────────────┘
   FTDI USB-RS232 ── oven DE9 ── HEXIN RS-232↔RS-485 (in chassis)
                                    └── RS-485 bus (12 zones, 4 sensors, VFD)

   opentorch-ui ◄── HTTPS + X-API-Key ──► Register (profiles in, sessions out)
```

### Layers

1. **Bus:** the only code that touches the serial port.
   - Card side: Modbus RTU at 2400 8N1. The cards' 6-byte write acknowledge is non-standard (`adr 06 regHi regLo crc`), so the bus layer does its own framing. Do not use a generic Modbus library for the cards.
   - VFD side: Modbus ASCII at 9600 7N2. Switch the port settings, do one exchange, switch back.
   - Timeouts, retries, CRC/LRC checks, statistics.
   - Bus access is serialised (a single thread or asyncio task), so there are no port conflicts.
2. **Devices:** `ZoneCard` (addresses 51–62), `SensorCard` (71–74, read only) and `Vfd` (ASCII slave 1). Typed methods such as `read_status()` → PV / output % / SV, `set_sv()`, `heat_on()`, `heat_off()`, `read_params()`, `run()`, `stop()` and `set_frequency()`.
3. **Supervisor:**
   - State machine: Idle → Heating → Running profile → Stopping → Fault.
   - Polling loop, safety rules (below), profiles/recipes (SV per zone + conveyor speed), and the stack light (AL2 on zone 1 = orange "heating").
   - Logs every reading and command to a CSV session log on local disk (SQLite later, if needed). The supervisor writes the log itself, so a session is recorded even when no UI is connected.
   - Checks every profile it is given against its own limits (the 280 °C SV cap, `--no-belt` only up to SV 100). It does not rely on checks in the UI.
   - Layers 1–3 run as one process, **`opentorchd`**, a systemd service. It is the only program that opens the serial port.
4. **Supervisor socket:** a Unix domain socket (`/run/opentorch/supervisor.sock`, readable by the `opentorch` group only), one JSON object per line.
   - Requests: `status`, `start {profile}`, `stop`, `belt {run|stop|hz}`, `set {svs, belt}` (draft sessions only, see "Tuning on the oven"), `heartbeat {client}`, `subscribe`. The profile goes in the `start` request as data (zone SVs, belt speed, name, source and version), so the supervisor does not need to know where it came from.
   - `subscribe` sends an event for each poll round (PV, OUT and SV of every zone, the sensors, the VFD) and for each change of state, fault or log message.
   - Any client can send `stop`, at any time. A stop is final (safety rule 1).
   - **The CLI:** `ovenctl.py` becomes a client of the socket (`status`, `heat --profile …`, `stop`, `watch`), so the oven can be run and watched from a terminal with or without the UI. A **direct mode**, where the CLI opens the serial port itself, stays for bench work and the simulator. It is allowed only when `opentorchd` is not running, and a lock file on the port enforces this (safety rule 6).
5. **UI:** `opentorch-ui`, a Django app in its own process and systemd service (see "UI design" and "Register integration").
   - Zone tiles (PV, SV, output %, state), start/stop, conveyor speed, profile selection, live chart, profile capture with the T1–T4 probes, fault display.
   - Shown in Chromium kiosk mode on the touchscreen, and viewable from other PCs on the LAN. The oven can also run headless, with the UI only in a browser on the LAN.
   - It reaches the supervisor only through the socket. If the UI stops or crashes, the supervisor carries on. If no UI is open for a set time while the oven heats, the supervisor stops the session (safety rule 11).

### Why the supervisor is a separate process

Decided 2026-12-13.

- **The UI can go away without any effect on the control loop.** In one process, this was only a rule ("a UI fault must never stop the supervisor"). In two processes, a UI crash, a memory leak, a bad dependency or a Django upgrade cannot touch the serial port or the safety logic. systemd restarts each service on its own.
- **A command line on the real controller.** The CLI uses the same supervisor as the UI, so a session started from a terminal follows the same safety rules and makes the same log.
- **The choice of UI framework is free.** The framework never touches the port, so it can be chosen for the Register integration (see "UI design").
- The cost is a small socket protocol and two services to deploy. Both are small.

**Implemented 2026-12-16** (`opentorchd.py`, `oven/server.py`, `oven/client.py`; tested on the simulator, not yet on the oven). The protocol is in the docstring of `oven/server.py`. Details decided in the code:

- **Two threads:** the control loop is the main thread and the only one that touches the supervisor. The socket server is an asyncio thread. `status` and `heartbeat` never wait for the bus. If the socket thread dies, the session is stopped, because nobody could send a stop.
- **A stop goes first.** It ends the poll round in progress, and it cancels a start that was sent before it and is still waiting.
- **The port lock is on the port itself** (pyserial `exclusive`, an flock), not a separate lock file, so a killed program leaves nothing behind.
- **Heat-off at start-up and at each power-up of the oven,** because the cards keep their last command if the service dies. A belt that already runs is adopted and stopped when the oven is cool.
- **`reset` was added** (acknowledge a fault). **`belt` is accepted in IDLE only;** in every other state the belt belongs to rule 10.
- **Not done yet:** stored drafts and the TOML import as a stored draft (they need the paste list from Register, so Phase 4), the systemd unit (Phase 5).

### Why a browser UI

- **Safety separation:** a UI crash or hang does not stop the control loop and safety logic.
- **Remote viewing:** the same page works on the touchscreen, a desktop or a phone.
- **Charts:** live temperature charts are easier to do well in a browser.
- **The Testomatic UI and its Register integration already exist as a web app** (see "UI design").
- A Qt/PySide app would give no remote view.

### Stack

Decided 2026-12-13 (replaces FastAPI + Jinja2 of 2026-11-24).

- **Supervisor (`opentorchd`):** Python 3.11+, pyserial and the standard library only (asyncio Unix socket server, JSON lines). No web framework.
- **UI (`opentorch-ui`):** Django 5 under ASGI (Daphne, since Phase 4 step 3), Django templates, SQLite for the UI's own data (local users, `DeviceSettings`, the profile cache, the upload queue). Live updates to the browser by **Server-Sent Events** from an async Django view that relays the supervisor's `subscribe` stream. Channels is not needed.
- **Front end:** server-rendered pages styled with CoreUI 4.3.2 (Bootstrap 5), CoreUI Icons and Bootstrap Icons, Chart.js 4.4.0 for the live chart, and plain JavaScript (Alpine.js only if it helps). No build step. All files are kept on the device, not loaded from a CDN. Details in "UI design".
- **Deployment:** two systemd services (`opentorchd`, `opentorch-ui`), and Chromium in kiosk mode for the touchscreen.

## UI design (decided 2026-11-24, framework changed 2026-12-13)

**Take the look from the SuperHouse Testomatic projects, and since 2026-12-13 their framework and Register integration too.** `register` and `testomatic-ui` (in `~/Dropbox/src/Testomatic-projects`, each with its own `CLAUDE.md`) are Django apps with the same visual identity. OpenTorch's UI is a Django app built the same way as testomatic-ui, so it looks like part of the same group and connects to Register in the same way.

### What Testomatic uses (surveyed 2026-11-24)

- **Backend:** Django 5, server-rendered templates, SQLite. One instance per tester, with a single-row settings model (`DeviceSettings`) for the tester's own configuration.
- **Front end, no build step:** CoreUI 4.3.2 (Bootstrap 5), CoreUI Icons 3.0.1, Bootstrap Icons 1.13.1, and Chart.js 4.4.0 in Register. Layout: sidebar (SuperHouse logo at the top, product logo and version at the bottom), top bar, footer; templates `base.html` → `base-with-sidebar.html` → `partial-sidebar.html` / `partial-topnav.html` / `partial-footer.html`. testomatic-ui copies Register's `static/css/style.css` and `static/js/script.js` by hand.
- **Live data:** none. Register's dashboard and Batches list poll every 30 s.
- **At the device:** Raspberry Pi with a 1024 × 600 capacitive touchscreen (Elecrow 7") and Chromium in kiosk mode (`Testomatic/Notes.md`). Register's **Display mode** hides the sidebar, header, footer and page heading for a wall-screen view (`?display=1`, `body.display-mode`, the `hide-in-display-mode` class); register#125 proposes a `/kiosk` URL for it.

### Why Django (decided 2026-12-13)

- **The oven becomes a satellite of Register, like a Testomatic tester** (see "Register integration"). testomatic-ui already has the Django code for this: `RegisterAuthBackend` (Register login with an offline fallback), `register_client.py` (`X-API-Key` as the device, and errors that tell "offline" from "rejected"), the local cache and sync pattern for finalised items, the `DeviceSettings` singleton, and the templates, top bar and avatars. In FastAPI all of this would be written and maintained a second time.
- **The supervisor is now a separate process** (see "Why the supervisor is a separate process"). The reasons for FastAPI below all came from the supervisor running inside the web server. They no longer apply.
- **Push updates work in plain Django.** An async view under ASGI can stream Server-Sent Events. The operator view only needs one-way push, so Channels and WebSockets are not needed. Check early that async views and SSE run well on the Pi.
- Django Ninja was considered (2026-12-13). It is a REST layer and adds no push channel, so it did not affect the decision. The UI's few REST calls (heartbeat, start, stop) are plain Django views.

### Why FastAPI and not Django (2026-11-24, superseded 2026-12-13)

Kept as the record. These reasons assumed that the supervisor ran inside the web server process. Also, Django can push updates with async SSE, so "Django would need Channels" overstated the case.

- **OpenTorch is a long-running control loop with a UI on it.** Testomatic's apps answer a request and stop. Here the supervisor owns the serial port and makes the safety decisions all the time.
- **Live readings matter.** A poll round takes about 2.4 s, and the operator watches the zones rise. That needs push updates (WebSocket or SSE). FastAPI has them built in, and fits the asyncio-style supervisor. Django would need Channels or a separate process.
- **Django's main strengths are not needed.** No ORM models (profiles are TOML files, session logs are CSV, SQLite later), no admin pages, one operator at one oven.
- **Register integration does not need Django.** If reflow sessions are later recorded against a Register Batch, call Register's REST API (`X-API-Key`) as testomatic-ui does.
- The rule that a UI fault must never stop the supervisor applies whichever framework is used.

### What to take from Testomatic

1. **The look:** CoreUI, the two icon sets, Chart.js, the sidebar / top bar / footer layout, the SuperHouse logo and a version in the footer. The templates carry over directly (both are Django).
2. **Display mode becomes the operator screen at the oven.** **Since 2026-12-22 (issue #5) every page has the operator screen's top bar and menu, and the CoreUI sidebar is gone:** the move between the two layouts was jarring (Jon). CoreUI is a desktop admin layout, and its sidebar wastes too much of a touchscreen. The kiosk URL on the oven's screen gives a full-screen operator view: zone tiles laid out like the oven (`media/zone-positions.svg`), the live chart, large Start / Stop controls, belt state and faults, with touch-sized targets. A browser on the LAN gets the full layout with the sidebar: profiles, session history, settings.
3. **One settings record for the oven,** like testomatic-ui's `DeviceSettings`: profile sync interval, belt speed calibration, time zone. The Register URL and the oven's API key are in the `.env` file, as in testomatic-ui (`REGISTER_API_URL`, `REGISTER_API_KEY`), and the settings screen only shows them (changed 2026-12-14). Settings that the supervisor needs to run safely (serial port, SV cap, cool-down threshold, heartbeat timeout) live in the supervisor's own configuration file, so the supervisor does not depend on the UI's database.
4. **No front-end build.** Server-rendered pages plus plain JavaScript, one SSE client and a heartbeat timer. No React or Vue.
5. **The Register integration:** `RegisterAuthBackend`, `register_client.py` and the sync pattern (see "Register integration"). testomatic-ui and Register copy shared files by hand today. **Decided 2026-12-18: they are now the shared package `register-satellite`** (beside `lcsc-toolkit` in `~/Dropbox/src/Testomatic-projects`): the Register client, `RegisterAuthBackend` with the offline fallback, `OperatorProfile` and the operator's avatar. Copying them again would put the same security code in three places once PhotoBox is built. OpenTorch's own calls (oven, settings, session upload) go in `ui/`, on top of its `RegisterClient`. testomatic-ui moves to the package later. **The UI stays in this repository, in `ui/` (decided 2026-12-18),** because it changes together with `opentorchd` and its socket.

### What to do differently

- **Keep every front-end file on the device, at fixed versions.** Testomatic loads its libraries from CDNs, and Register pins some at `@latest` (simplebar). The oven's Pi may have no internet, and the safety UI must not depend on it.
- **Check Chart.js on the Pi early.** The load should be small (16 lines of about 750 points for a 30-minute session), but if redrawing is slow in Chromium on the Pi, uPlot is much lighter.
- **Live updates, not polling.** The supervisor pushes each poll round to the UI, and the UI passes it on to each browser by SSE.

### Screens (operator view sketched 2026-12-13)

Sketches: design canvas "OpenTorch operator view" (claude.ai artifact, private to the user): https://claude.ai/artifact/XB3FMnLGYFHgTKVrCysUzN. It holds the operator view in its heating, ready, cooling and fault states and in dark mode, the probe calibration screen and the wall display. All values in it are sample data.

- **Screen sizes (decided 2026-12-14):**
  - **Oven display ordered:** HOWENS 10" IPS, 1920 × 1200 (16:10), HDMI, touch and power by USB-C, 60 Hz, 300 cd/m², glossy, VESA 75 mm, listed for Raspberry Pi 5/4/3/Zero. The listing gives "10"" but a pixel pitch of 0.12445 mm, which is a 239 × 149 mm panel (11.1"). Measure it when it arrives. The listing also gives a vertical viewing angle of 60° (178° horizontal), which is unusual for IPS: check the view from the operator's position before choosing the mounting height and angle.
  - **Reference layout: a 1280 × 800 CSS viewport.** Each screen gets the device scale factor that brings it close to this, set in the kiosk start command (`--force-device-scale-factor`): 1.5 for the 1920 × 1200 display, 1.0 for a 1280 × 800 one. The sketches are drawn at the reference size.
  - **Touch targets:** at a scale of 1.5, a 44 px target is 8.2 mm on this panel (7.5 mm if it is really 10.1"). That is a little under the usual 9 mm guidance, so the smaller buttons ("End pass", "Change profile", the theme button) get at least 52 px. The zone tiles and the action button are much larger already.
  - **Fluid inside the reference size:** the control column has a fixed width; the zone grid and the chart take the rest (CSS grid `fr` columns, Chart.js resizes itself), so 16:9 and 16:10 screens both work. Below about 1000 CSS px wide (a tablet, or a narrow browser window on the LAN) the columns stack, with the action button first.
  - The wall display has its own layout, scaled the same way for a 1080p or 4K screen.
- **Operator view** (kiosk, the default on the touchscreen, 1280 × 800 CSS px):
  - **Menu** (decided 2026-12-14): a 52 px button at the left of the top bar opens a panel with Operator view, Profiles, Session history, Settings and Log out. Profiles and Settings are disabled while heating, with the note "Not while heating". Tapping outside the panel closes it. Every screen except the wall display gets the same top bar and menu.
  - Top bar: the whole bar takes the state colour, with the state as a word (see "Oven states"), a message, the Register link state, the number of open UIs, the dark-mode button, the operator's name and avatar (as in Register: Gravatar, or initials) and a **24-hour clock**.
  - Layout: the control column (action button, profile, probes, oven) on the left, the zone tiles and chart on the right.
  - Zone tiles in the oven's physical layout (top row T1–T4 + Z9, bottom row B1–B7) with the belt between them.
  - Live chart of every zone's PV. **Tap a zone tile to select it:** a ring on the tile, its line drawn heavier and the others faded, its SV as a dashed line, and its PV, SV, output and over-temperature trip point in the chart header. Tap it again to clear. Only the selected zone's SV is drawn, because 12 SV lines would hide the data. There is no separate zone detail view: PID values and other card parameters are for an engineering page on the LAN (to decide).
  - Event markers on the chart: "Setpoint reached" (the first time every zone is within 2 °C of its SV), "Cool-down began" (Stop) and "Fault, heaters off".
  - Profile card: the paste profile name and a small chart of its target curve with the heat, soak, spike and cool phases, then the oven settings in use (version, belt speed, SV range). The profile points are dots on the curve. A phase band shows its start and end time and temperature, and its length, as a tooltip, only while the pointer is over that band. On the touchscreen a tap on a band shows it, and a tap anywhere else hides it. The values are not shown at all times, because they would crowd a small chart. See "Register integration" for the two parts of a profile.
  - One large action button: Start heating, Stop heating or Acknowledge fault. It is at the top of the left column, above the profile card, so it stays in the same place in every state (the profile card is taller in the ready state, where it has "Change profile").
  - Probes card: T1–T4 readings, and "Record pass" / "End pass" to capture a probe pass. After a pass, "Pass report" opens the calibration screen.
  - Oven card: belt, heater contactor, bus misses, open UIs. **No idle-shutdown countdown** (decided 2026-12-13).
  - **Oven off state (decided 2026-12-14):** **whenever no device answers and the oven is not heating, the operator view shows OFF and "Press Start on the oven. The oven has no power until the green button is pressed." in place of the Start button.** The cards, sensors and VFD have no power until Start is pressed (V1/V2 are 0 V until Start, measured 2026-10-12), so this covers power-on and the 30-minute idle timer alike. **One message for every case:** the supervisor does not work out why the oven is off, because a different message would not change what the operator does. Zone tiles and probes show "—", the chart has no lines, and IDLE returns by itself when the devices answer (while the oven is off, the supervisor tries one zone card per poll, about every 2 s, each card in turn, so one dead card cannot hide the others). See "Oven states".
    - **Not the same case:** some devices answering and others not is a bus problem, shown as such. The serial adapter missing is shown as "USB serial adapter not found". Any loss while heating is a fault (rule 3).
- **Tuning** (sketched 2026-12-14; "Tune" on the profiles screen; see "Tuning on the oven"): the same layout as the operator view. Left: Stop heating at the top, the draft card (revision on the oven, what it changed, "Save as version", "Discard draft"), probes, and the probe passes of this draft with their results and reports. Right: zone tiles in the oven layout with PV and SV; tap a tile to select it and step its SV with −5, −1, +1 and +5, with its trip limit shown (and the lower limit that applies once the PV is below it, rule 12); the belt with ±0.1 Hz. Changed but not applied values are purple. A bar at the bottom lists the waiting changes with "Undo changes" and "Apply as rev N". The chart marks each revision and each probe pass, and draws probe T1 during each pass (not between passes, when the probe is outside the oven).
- **Probe calibration:** one probe pass plotted against the paste profile's target curve, with the liquidus line. A table gives each `profile_report.py` measure, its target from the curve, and the difference (there is no process window since 2026-12-17; the sketch still shows one). The operator moves between passes, and saves a pass to Register or discards it. This is how the oven settings are tuned to meet the paste profile.
- **View-only wall display** (1920 × 1080, dark): a large state banner, large zone tiles, the chart, belt, probe and operator. No controls. **It does not count as an open UI for the heartbeat** (decided 2026-12-13; see safety rule 11).
- **Dark mode:** a per-user setting, stored against the Register user on the oven, so it follows the operator.
- **Profiles** (sketched 2026-12-14; opened from "Change profile" in the ready state): left, the synced list, like testomatic-ui's Test Suites page, with the sync time and an "Update now" button. Each row shows a small target curve, the paste name, the R350 settings name and version, the belt speed and the last probe pass result (the sketch colours it by the process window, which is gone since 2026-12-17; show the peak and its difference from the target instead), and an "In use" badge. Right, the selected profile in its two parts: the target curve with numbered points and a table of their times and temperatures, and the liquidus line; then the R350 settings (12 SVs in the oven layout, belt speed). Footer: the last probe pass with a link to its report, and "Use this profile". Settings with no probe pass yet can be used (decided 2026-12-14), and are marked "No probe pass yet". "Tune" opens the tuning screen with a draft of the selected settings.
- **Session history** (sketched 2026-12-14): left, the sessions, newest first, with filters (All, Probe passes, Faults, Not uploaded). Each row: date and time, heating time, how it ended (stopped by the operator, fault, no UI for 5 minutes), the paste and settings, the number of probe passes and the upload state (uploaded, waiting, local only). Right, the selected session: how it ended; facts (operator, heat-on and heat-off times, heating time, time to setpoint, where it was started from, bus misses, Register upload state and the next retry); the session chart with the zones, probe T1 during passes, the probe-pass bands, revision markers for a draft session and the event markers; and the probe passes with their results and report links.
- **Settings** (sketched 2026-12-14; menu, not while heating): left, what the screen can change, with one "Save changes" button: Register (connection state, last profile sync, sessions waiting to upload, "Sync now", automatic sync every 15 minutes, every hour or at start-up only), belt speed calibration (mm/min at 1 Hz; until it is set, screens show the belt speed in Hz only), and the time zone. Changes need the tuning permission. Sound: a chime when the oven becomes READY and a chime on a fault, each switched on or off (decided 2026-12-15). Right, read only: the safety limits from the supervisor's configuration file (highest SV, over-temperature margin, bus-loss rule, belt cool-down, highest SV without the belt, the no-UI timeout), so a browser can never change them; and the system (serial adapter, software versions, session logs and free space, the wall display address, up since). Dark mode is not here: it is the per-user button in the top bar.
- **Login** (sketched 2026-12-15): Register email and password, checked as in testomatic-ui (`RegisterAuthBackend`, with the cached password hash when Register cannot be reached). The top bar shows the oven state, so it can be seen without logging in. Left, the people who logged in on this oven in the last 30 days as large tiles (avatar, name, last visit) plus "Someone else"; a tap fills in the email, so most logins need only the password. Right, the form and a "Log in" button. **On-screen keyboard:** Chromium in kiosk mode has none, so the kiosk UI has its own: one keyboard component for every text field (letters, `@`, `.`, `.com`, numbers, shift, delete, Next / Log in on the login page), and a number pad for number fields such as the belt calibration (decided 2026-12-15). It is shown on the kiosk only; browsers on the LAN use their own keyboard. "Log out" in the menu returns here. **No automatic logout (decided 2026-12-15):** the oven is in a secure production area where only people allowed to use it are present, so a login never times out, on the kiosk or on a LAN browser (a long-lived Django session). It ends only when someone logs out or another person logs in. Login is kept so that each session, probe pass and tuning change records who made it.

## Register integration (decided 2026-12-13)

**The oven is a satellite device of Register, in the same way as a Testomatic tester.** Reflow profiles are set up in Register and synced to the oven. Session logs go from the oven to Register for reporting. Operators log in with their Register credentials. All Register traffic goes through `opentorch-ui`. The supervisor never talks to Register, so a network fault cannot affect a session.

**On the oven (`opentorch-ui`), following testomatic-ui:**

- **Login:** a port of `RegisterAuthBackend`. Register checks the credentials (`POST /api/v1/auth/verify/`, sent as the oven). If Register cannot be reached, the locally cached password hash is used. A local superuser stays for bring-up and as a break-glass path.
- **Profiles:** a local cache of Register's finalised (SAVED) reflow profiles, synced by a management command (cron), an "Update Now" button, or at start-up. It never deletes. The oven runs from the cache when Register cannot be reached. At start, the UI sends the chosen profile to the supervisor with its Register ID and version, and the supervisor writes them into the session log.
- **"Run" became "session" (decided 2026-12-18),** in the code, the socket status (`session`), the log names (`logs/session-<time>.csv`, `oven/sessionlog.py`), the UI and Register (`ReflowSession`, `POST reflow/sessions/`). A batch oven runs a cycle for each load, but this conveyor oven heats up, holds its settings for the day and stops; the part that repeats is a board going through (a probe pass). A session goes from heat-on to the stop. Logs from before the change keep their `run-` names, and records of earlier test runs (the reliability run, the reflow profile run) keep the word.
- **Session upload:** the supervisor writes each session log to local disk. The UI finds new logs, and queues each one for upload with the profile and version, the operator, the start and end times, how the session ended (completed, stopped by the operator, fault and its reason, no UI) and the `profile_report.py` result if it was a probe pass. It retries until Register accepts the session. Nothing is deleted from the oven after an upload. **What Register needs (register#171, `register/API.md`):** a `session_uuid` made at the start of the session; `heat_on_dt`, `ready_dt` and `heat_off_dt` in order and with a time zone (the Pi has no clock battery by default, so its clock can jump when it gets network time: take the heat-on time once and add the elapsed time from the session log); and the session log's `elapsed_s` for the revisions and probe passes. A `400` or `422` will not go away by itself: stop retrying, and show the message.

**In Register (new work in the Register repository): planned in detail in `register/REFLOW_PLAN.md`** (`~/Dropbox/src/Testomatic-projects/register/REFLOW_PLAN.md`, 2026-12-16), as issues register#168 (models), #169 (staff pages), #170 (oven key, `auth/verify`, settings sync), #171 (uploads) and #172 (session pages). Summary:

- **A new staff-only app `reflow`** with `OvenType` (the oven model and its zone layout, SV and belt limits) and `Oven` (one physical oven, with its own `api_key` like `Tester`).
- **A profile has two parts. Only the oven settings have versions (DRAFT/SAVED, like Test Suites; changed 2026-12-17):** the paste profile (`ReflowProfile`: the paste and its target curve, as a temperature and a time for the end of each of the heat, soak, spike and cool phases, from 25 °C at 0 s, the same as `Target` in `profile_report.py`; the paste's process window was removed on 2026-12-17, because target temperatures at target times are enough) and the oven settings (`OvenSettings`, a named set per paste profile and oven type, + `OvenSettingsVersion`: SVs, belt speed, source REGISTER/OVEN, `based_on`). The supervisor runs the oven settings; it cannot follow a time/temperature curve directly, because each zone holds a fixed SV and the board meets the zones as the belt carries it through. The calibration screen checks probe passes against the paste profile.
- **`ReflowSession` and `ProbePass`:** each session with its CSV log, the settings as run, operator, start source, heat-on, READY and heat-off times, end reason and bus misses; only the probe passes the operator saved.
- **API with the oven's own key** (new `AuthByUserOrOvenApiKey`): `auth/verify` (changed to accept an oven key), `reflow/oven/`, `reflow/settings/` (latest SAVED version of each set for the oven's type; never a DRAFT), settings upload (`409` on a conflict), session upload (repeat-safe by a `session_uuid` made by the oven; testomatic-ui#6 can use the same pattern) and passes upload.
- Decisions (2026-12-16): ~~version the paste profile too~~ (dropped 2026-12-17); `OvenType` + `Oven`; the oven's own key; upload saved passes only. Later: link a session to a Register Batch, and reports across sessions.

### Tuning on the oven (decided 2026-12-14)

Editing in Register and syncing after every probe pass would make tuning slow, so **oven settings can also be edited on the oven**. The paste profile (the target curve) stays Register only: it comes from the datasheet and is not tied to an oven.

- **Drafts:** "Tune" on a settings set makes a local draft, a copy of one version (for example "Trial 1, draft from v3"). ~~Only users with a tuning permission in Register can tune (mechanism to define); operators can only choose a profile.~~ Changed 2026-12-18: anyone who can log in may tune.
- **Revisions:** each set of changes applied to the oven is a numbered revision of the draft (rev 1, 2, 3 ...). Every probe pass and session log records the revision and the exact SVs and belt speed, so no history is lost.
- **Changes during a session (draft sessions only):** the SVs and the belt speed of a draft session can be changed while the oven is hot, through the supervisor's `set` request. The oven takes 10 minutes or more to settle, so a stop and restart for each change would make tuning slow. Each change is logged with its time and shown as a marker on the chart. A session from a SAVED version cannot be changed. See safety rule 12.
- **Save:** "Save as version" makes the draft a SAVED version on the oven and queues it for upload to Register (the same queue as session logs), as the next version of its named set or as a new named set. It can be used at once, marked "Not yet in Register" until the upload is accepted.
- **Conflicts:** Register gives the version numbers. An upload says which version it is based on. If Register has a newer version of that set, it refuses the upload, and the oven saves the draft as a new named set (for example "Trial 1 (oven, 14 Dec)"). Nothing is merged or overwritten.
- **Register work:** an endpoint that accepts a settings version from the oven, and two fields on the settings model: the source (Register or the oven) and the version it is based on.
- **CLI (decided 2026-12-14, replaced 2026-12-18: no TOML import, see Phase 4 step 5):** `ovenctl` runs a draft by name through the supervisor, and exports a draft as TOML. **A TOML file given to `ovenctl heat --profile` is imported as a new draft before it runs**, so every session belongs to a profile, is listed in the session history and can be uploaded. The TOML format gets a `paste` key with the name of a synced paste profile (for example `paste = "AIM M8 SAC305"`); the import refuses a file whose paste is missing or unknown, and lists the paste profiles it knows. The draft is named after the file's `name`, and it is not based on a version, so when it is saved it goes to Register as a new named set. The separate local TOML profiles end; `profiles/*.toml` stay only as import files.

## Oven states (decided 2026-12-15)

The supervisor owns the oven state and publishes it on the socket. The UI, the wall display, the CLI, the session log and (later) an RGB LED strip all show the same state. Every label is one word. **Implemented in `oven/supervisor.py` (2026-12-16), tested on the simulator, not yet on the oven.** Not done yet: the "Ready in about 8 min" estimate, and the publishing on the socket.

**The key distinction is HEATING against READY.** Heating up takes some time, so the operator starts a session and walks away. The change to READY tells them to come back and load boards. The stack light cannot show it (it is orange the whole time the heater contactor is in).

| State       | Meaning                                                                        | Enters when                                                                               | Leaves when                                                                                     |
|-------------|--------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------|
| **OFF**     | The oven has no power: no device answers                                        | No device answers while not heating (power-on, the idle timer, E-stop)                    | The devices answer → IDLE                                                                       |
| **IDLE**    | Powered, heaters off, belt stopped. A session can be started.                      | The devices answer; the cool-down ends                                                     | Start → HEATING; the idle timer → OFF                                                           |
| **HEATING** | Heaters on, zones not yet settled at their setpoints. Do not load boards.     | Start; READY lost; a tuning change applied                                                 | Every zone settled → READY; Stop → COOLING; a fault → FAULT                                     |
| **READY**   | Heaters on, every zone settled at its setpoint. Load boards.                  | Every zone within ±10 °C of its SV for 3 minutes in a row                                  | A zone outside ±15 °C of its SV for 1 minute → HEATING; Stop → COOLING; a fault → FAULT         |
| **COOLING** | Heaters off, the belt runs to cool the oven (safety rule 10)                  | Stop; the no-UI timeout (rule 11); a fault acknowledged                                    | Every zone below the cool-down limit (80 °C) → IDLE; Start → HEATING                            |
| **FAULT**   | Heaters off because of a fault; the belt cools the oven. Start is locked.    | Any fault rule (bus loss, over-temperature, belt)                                          | Acknowledged → COOLING (or IDLE if already below the cool-down limit)                           |

- **READY rule:** the numbers (±10 °C for 3 minutes to enter, ±15 °C for 1 minute to leave) are starting values, in the supervisor configuration. Check them against real sessions. The band was ±5 °C (the vendor's stated control accuracy) until 2026-12-16, see the next item; the 3-minute hold keeps a short overshoot (up to +11 °C, Z11 on 2026-11-04) from counting; the wider limit to leave stops READY from flickering when a board load pulls a zone down for a moment.
- **READY band changed from ±5 to ±10 °C (decided 2026-12-16), because ±5 °C was too tight on real logs.** The two all-zone runs at SV 100 of 2026-11-04 were replayed through the rule:

  | Band to enter | READY in the 30 min run (19:51) | READY in the 10 min run (20:38) |
  |---------------|---------------------------------|---------------------------------|
  | ±5 °C         | 24.6 min after heat-on          | Never                           |
  | ±8 °C         | 13.5 min                        | 6.9 min                         |
  | ±10 °C        | 11.2 min                        | 6.8 min                         |

  In the last 15 minutes of the long run, Z1 was still 4 to 7 °C above its SV and Z3 3 to 5 °C. At reflow SVs, a zone beside a hotter one (Z9/Z10 at 160 beside Z11/Z12 at 255/260) can stay far above its SV, so READY may never come with a band around the SV alone **(inferred)**. Check this on the first profile run; if so, READY needs another rule, for example "the temperatures have stopped changing". The values are `Limits.ready_band` and the other `ready_` fields.
- **Details decided in the code (2026-12-16):** a zone that only runs as the contactor enable (Z1 at SV 5) does not count for READY. A missed poll does not restart a READY timer, but READY needs an answer from every zone. FAULT stays latched while the oven has no power. After OFF, the belt is not started again: if the drive lost power the oven goes to IDLE, also when it is still hot; if the belt is still running (a bus break, not a power loss) it goes back to COOLING. Start is refused if a zone is already over the limit it would have in the new session.
- **Restarts are allowed:** Start works in COOLING as well as IDLE (decided 2026-12-15). Reheating a warm oven is quicker, and the cards do not care.
- **Not states:** tuning is a property of the session (a tuning change sends the oven back to HEATING until it settles, which also shows when the next probe pass is worth doing); recording a probe pass happens inside READY; the idle timer and the no-UI timeout are causes of transitions.
- **HEATING shows an estimate,** for example "Ready in about 8 min", from the current rate of rise, and later from how long the same profile took last time.
- **Colours (decided 2026-12-15):** the state colour fills the whole top bar (and the wall display band), so it can be seen across the room. Text colour follows the fill for contrast:

  | State   | Fill                 | Text  |
  |---------|----------------------|-------|
  | OFF     | Dark grey `#374151`  | White |
  | IDLE    | Light grey `#D1D5DB` | Dark  |
  | HEATING | Orange `#F97316`     | Dark  |
  | READY   | Green `#15803D`      | White |
  | COOLING | Yellow `#FACC15`     | Dark  |
  | FAULT   | Red `#DC2626`        | White |

  - **The state label** is a white pill with rounded ends on the coloured bar, its text in a darker shade of the state colour so it can be read on white: OFF and IDLE `#374151`, HEATING `#C2410C`, READY `#15803D`, COOLING `#854D0E`, FAULT `#DC2626`.
  - **State colours are used only for the state.** Buttons never use them: Start heating and the other main actions are primary purple-blue (`#321fdb`); Stop heating and Acknowledge fault are near-black (`#1f2937`), Stop with a stop icon. A big green Start on an IDLE screen would read as READY from a distance, and a red Stop would look like a fault. Small green and amber text inside content (probe results, upload state) is still allowed.
  - **Do not rely on colour alone:** orange/yellow and green/red are the pairs most often confused (about 1 in 12 men have a red-green colour vision deficiency). The state is always shown as a word, large on the wall display. The LED strip, when it comes, adds a pattern: HEATING pulses slowly, READY is steady, FAULT flashes.
  - **The stack light will not match:** it is hard-wired, green while powered and orange while the heater contactor is in, so it shows orange in both HEATING and READY. The screen is the reference.
- **Events:** the change to READY, losing READY and a fault are events. Every screen and the wall display change at once. The kiosk can play a chime on READY and on a fault, switched on or off in the settings screen (decided 2026-12-15; the HOWENS display has a built-in speaker). Later: an RGB LED strip driven by the state, visible at a distance and independent of the stack light.

## Safety requirements

These come from `vendor-software-issues.md`.

1. **A stop is final.** After a stop, nothing turns a heater back on until the operator explicitly starts again. This is the opposite of the vendor bug, where the patrol loop re-enabled zones after Stop Heating.
2. **Controller over-temperature cut-off**, independent of the UI and tested. The cards also regulate themselves, but the vendor's PC-side cut-off did not work. **Implemented:** a heating zone trips at the highest SV among itself and its physical neighbours + margin (20 °C), any other zone at the highest SV + margin (2026-11-16: neighbour-aware, because a zone beside a hotter one is heated past its own SV; in the production SVs Z9/Z10 at 160 sit beside Z11/Z12 at 255/260). For such a zone a card that keeps heating is caught later (Z9 at 280 instead of 180).
3. **Communication loss turns heaters off.** If a card stops answering, or the bus fails, the controller commands all heaters off and shows a fault. Single missed replies do happen while heating (1–5 per few minutes on some runs, probably switching noise; 2026-11-03), so retry each read and only fault after several consecutive misses. **Decided (2026-11-04):** keep the `ovenctl.py` defaults, 2 reads per poll and a fault after 3 failed polls in a row (6 failed reads, about 7 s at 2.4 s per poll round). Evidence: the 30-minute all-zone heating run had 0 misses in 744 polls per device, and every miss seen on 2026-11-03 was a single one followed by a good read.
4. **Hardware watchdog (Phase 5).** The cards keep heating at their last command if the Pi dies, and software cannot fix that. **Decided 2026-12-18 (Jon): a relay contact in series with the heater contactor's coil** (the circuit that zone 1's AL2 output switches), held closed only while `opentorchd` sends pulses, so the heater mains drops if the Pi or the service stops. The cards, the sensors and the belt keep their power, so the belt still clears the oven (rule 10) and the readings stay available. The other options were the V1 12 V rail (it also powers the cards, so all readings go dead) and the Start latch (it also stops the belt). Design and test: Phase 5, step 4.
5. **Defined conveyor behaviour on fault.** The VFD keeps running if communication stops (factory default, watchdog disabled). Decide whether the controller stops the belt on a fault, or keeps it running to clear boards from the oven. Consider enabling the VFD's own comms watchdog (Pr 9-03).
6. **One master on the bus.** Connect either the vendor PC or the controller, never both.
7. **Never overwrite the per-card PID values.** They are tuned per card and differ widely (see `CLAUDE.md`, Session 8). Read and keep them.
8. **Self-tune (`0x1022 = 0x03`) is not used** until it is understood. The manual warns that losing power during tuning can corrupt a card.
9. **Use zone 1 as the master heater cut-off.** Zone 1's AL2 output (active while zone 1 runs with AL2 = 400) switches the heater contactor (confirmed 2026-11-03). Stop and fault paths send heat-off to zone 1 (and AL2 = 0) first, then to every other zone. Confirmed 2026-11-03: dropping zone 1 cuts heater mains while another zone's card is still commanding heat (its SSR stays driven but the heater gets no mains). PVs keep rising for about a minute after a stop (heat stored in the plates); over-temperature rules must allow for that. Zone 1 must be running for any zone to heat, and it is a single point of failure.
10. **The conveyor runs while the oven is hot (implemented in `oven/supervisor.py` and passed on the oven 2026-11-04; cool-down default 80 °C, no-belt runs limited to SV 100).** The oven cools about 1 °C per minute with the lid closed, and its 30-minute idle shutdown stops the belt, so in practice the cool-down lasts at most 30 minutes, the same as the vendor's delayed shutdown. Holding the oven on longer would need the heater contactor in, so it is not done. The manual says the shutdown cool-down must run with transport on "so that the chain doesn't overheat", and the vendor software will not start inspection until transport is started. So the controller must (a) start the conveyor before heat-on, and refuse to heat if the VFD does not report running (2101H), and (b) keep it running after heat-off, and after a fault, until every zone is below a set temperature, then stop it. The 30-minute idle shutdown stops the belt with the oven, so (b) must finish before it (the countdown restarts when the contactor drops). The reliability run of 2026-11-04 (SV 100, 30 min) ran with the belt stopped: acceptable at 100 °C, not at reflow temperatures. This also partly answers rule 5: on a fault, keep the belt running.
11. **An unattended session stops itself (UI heartbeat, decided 2026-12-13; implemented in `oven/server.py` 2026-12-16, to be tested on the oven).** If no UI is open for a set time while the oven heats, the supervisor stops the session. This is for convenience more than safety: an operator on the LAN can close the browser window, or their computer can crash, without a stop, and the oven must not then heat for hours with nobody watching. It is not a replacement for the hardware watchdog (rule 4), which covers a dead supervisor.
    - **Any open UI satisfies the heartbeat.** Each open UI page (the kiosk on the touchscreen or a browser on the LAN) sends a heartbeat to `opentorch-ui` about every 15 s, and the UI passes it on to the supervisor with the page's ID. So the oven can run headless with the UI only in a browser on the LAN, and one viewer can close a window while another stays open. The heartbeat comes from the browser page, not from the Django server, because a running server with no page open means nobody is watching. With the kiosk open on the touchscreen, the timeout only acts if the kiosk browser fails.
    - **Timeout: relaxed, 5 minutes by default** (set in the supervisor's configuration). It gives the operator time to open the UI again, or to act otherwise, without the session being interrupted. It also covers the UI service restarting, and browsers that slow down timers in background tabs (Chromium can run them only once a minute).
    - **When it expires:** the supervisor does a normal stop (heat-off with zone 1 first, AL2 = 0, then the belt cool-down of rule 10) and logs the reason as "no UI for 5 min". The stop is final (rule 1).
    - **Only a page with someone logged in counts (decided 2026-12-15).** The login page does not count, not even on the kiosk: if the operator logs out while the oven is running, there may be no other convenient way to stop it, so the session must time out and stop 5 minutes later unless someone logs in again. **"Log out" during a session asks first** ("Log out while the oven is running? If nobody logs in, the session stops at 14:36 ...", with "Stay logged in" and "Log out"), and **the login page shows the deadline while a session is going** (header and an amber notice: "Nobody is logged in. The session stops at 14:36 unless someone logs in.") (both decided 2026-12-15).
    - **A view-only display does not count (decided 2026-12-13).** A wall display only receives updates and sends no heartbeat. If it counted, a screen on the wall would keep a forgotten session heating indefinitely.
    - **No countdown on screen,** except on the login page during a session (above). A logged-in UI satisfies the heartbeat itself, so it would always show the countdown as stopped.
    - **The CLI counts as an open UI (confirmed 2026-12-13).** A connected `ovenctl` that started or is watching the session sends heartbeats too. So a session started from a terminal continues while that `ovenctl` stays connected, and stops 5 minutes after it disconnects if no other UI is open.
    - The timeout applies only while heating. When the oven is idle or cooling down, the heartbeat has no effect.
12. **Setpoint changes during a session are for draft sessions only (decided 2026-12-14; implemented 2026-12-16 in `Supervisor.change()` and the `set` request, to be tested on the oven).** The supervisor accepts `set` only while it runs a draft, and checks each change as it checks a start: the SV cap (280 °C) and the no-belt limit. The over-temperature limits (rule 2) are calculated again from the new SVs. **When an SV goes up, its limits go up at once. When it goes down, the limits follow the PV down:** a lower limit only takes effect when the PV is below it, so a cut of more than the margin (20 °C) does not trip the zone at once. A stop is still final (rule 1), and `set` cannot start heating.
    - **Details decided in the code (2026-12-16):** `set` changes only zones that are in the session, so it can also not turn a zone on or off. On the way down, a zone trips at the old limit or at its lowest PV since the change + 20 °C, whichever is lower, so a zone that starts to rise again is caught early. The new limit takes effect when the PV is 5 °C below it, because PV noise of 1 °C at the limit would otherwise trip the zone. This applies to neighbours and to zones outside the session too. If a card or the drive does not take its value after the retries, the session stops as a fault, because the oven would heat at unknown settings.
    - The profile in the `start` request has `draft: true` for a draft. The service refuses `set` without it. `set` can carry the new revision name (`version`), and the status lists every change of the session with its time, for the chart markers.

## Phases

| Phase | Work | Runs on | Done when |
|---|---|---|---|
| **0. Probe (read-only)** | `controller/probe.py`: read PV/output/SV from all 16 cards, read the parameters of each zone, read VFD status registers 2100H–2106H. Exercises the 2400 ↔ 9600 7N2 switching. No writes. | MacBook + FTDI USB-RS232 adapter on the oven DE9 | All devices read reliably over a 10-minute run with zero CRC errors, and the switching causes no errors. **Done 2026-11-03.** |
| **1. Controlled writes** | Single-zone tests: write a low SV, heat on/off, confirm the 6-byte ack. **Map zones to physical heaters** (heat one zone at a time and see which column warms). VFD run, speed, stop. | MacBook | Each command is confirmed on the oven, and the zone → heater map is recorded in `CLAUDE.md`. A reliability run with heating on (missed replies seen while heating). **Done 2026-11-04.** |
| **2. Library + simulator** | `bus` and `devices` modules with unit tests, using the recorded captures as test data. A **simulated oven** (fake cards with simple thermal behaviour) so the supervisor and UI can be developed without the oven. | Anywhere | Tests pass. The simulator runs the same code path as the real bus. |
| **3. Controller service** | Supervisor state machine, safety rules, logging, profiles, a command-line interface. Then (decided 2026-12-13) the supervisor as the `opentorchd` service with its socket, `ovenctl.py` as a socket client with the direct mode kept, and the heartbeat timeout (safety rule 11). | MacBook, then Pi | A full heat-up, hold and stop on the real oven from the CLI, with the safety rules tested (stop is final, comms loss, over-temperature). Then the same run through `opentorchd`, and a test of the heartbeat timeout on the simulator and on the oven. |
| **4. Web UI** | `opentorch-ui` (Django): zone tiles, controls, live chart (SSE), profiles, probe capture, fault display, heartbeat, Register login, profile sync and session upload. Tuning on the oven (drafts, revisions, saving and uploading settings versions). From Phase 3: stored drafts in the supervisor, and the TOML import as a draft. The Register side (register#168 to #172) is done since 2026-12-17. | Pi + LAN | The operator can run a normal job from the touchscreen with a profile from Register, and the session appears in Register. Killing the UI during a session has no effect on the session. |
| **5. Pi deployment + hardware watchdog** | Kiosk set-up, auto-start, watchdog relay wiring, operator procedure. | Pi at the oven | The vendor PC is no longer needed. The watchdog cuts heater drive when the controller is stopped. |

### Phase 4 steps

1. **Skeleton (done 2026-12-18, on the Mac; 20 tests pass):** `ui/` as a Django 5.2 project (`conf/`, `core/`), with the Testomatic layout (sidebar, top bar with the operator's avatar, footer with the version), login through Register from `register-satellite` (offline fallback included), the `DeviceSettings` page (profile sync interval, belt mm/min at 1 Hz, time zone, READY and fault chimes; the Register URL and key read only), and a placeholder operator view. The front-end libraries are in `ui/static/vendor/` (CoreUI 4.3.2, CoreUI Icons 3.0.1 free set, Bootstrap Icons 1.13.1, SimpleBar 6.3.3, Chart.js 4.4.0), and no page loads anything from the internet. Dev server port 8002. Set-up: `ui/README.md`.
2. **Profile sync from Register (done 2026-12-18, on the Mac; 53 tests in all):** `ui/profiles/` keeps a local copy of the oven (type, zone layout, limits), the paste profiles and the SAVED settings versions. `manage.py sync_profiles` (at start-up, and `--if-due` from a timer for the interval in Settings) and "Update now" use one code path. A sync reads everything first and changes the copy in one transaction, so a failed sync changes nothing; it never deletes, and a SAVED version is never changed (only whether Register still lists it). Versions that this oven cannot run are skipped and listed on the page. The Profiles page: the list with a small target curve for each, and the selected profile's target curve (Chart.js, with the liquidus line), its points, and the SVs in the oven layout with the belt speed (and mm/min when the belt calibration is set). "Use this profile", "Tune", "In use" and the last probe pass come with steps 3 to 5.
3. **Operator view (done 2026-12-18, on the Mac with `opentorchd --fake`; 77 UI tests):** the app is `ui/operator_view/`, because `operator` is a module of the Python standard library. It has the zone tiles in the oven layout, the profile card, the probes, the oven rows, the chart (30 minutes, history from the session log; **since 2026-12-22, issue #7, the chart shows the last 30 minutes in every state, from opentorchd's `history` request: an in-memory buffer of the zone and probe PVs, lost when opentorchd restarts; a missing reading is a gap**), Start / Stop / Acknowledge, the heartbeat (safety rule 11, a logged-in page only, with the "Log out" question and the deadline on the login page) and the six states with NO SERVICE when opentorchd does not answer. Decisions:
   - **Live data as Server-Sent Events, through Daphne (ASGI).** The async view relays opentorchd's `subscribe` stream (`oven/client.py`, `subscribe()`). Under WSGI Django collects a stream into one list, so the dev server is Daphne's `runserver`, and the UI runs under Daphne on the Pi too. A browser keeps one connection for each page: over plain HTTP at most 6 pages from one browser.
   - **The chosen profile is for the oven, not for each operator** (`ChosenProfile`, one row). "Use this profile" on the Profiles page sets it, and the next Start, from any page, uses it. It cannot change while heating; neither can the Settings.
   - **A session started from the UI is not a draft,** so `set` (safety rule 12) refuses it. Tuning comes in step 5.
   - **The page stacks below 1200 CSS px** (the zone tiles get too narrow side by side), and on a phone the zone tiles scroll sideways.
   - Not yet: "Ready in about N min", the probe pass on the profile card, dark mode and the wall display (step 6). Not yet tried on the oven.
   - Seen on the simulator: during the heat-on set-up (a few seconds), opentorchd's status already said HEATING but still carried the previous session's profile and session. The page handles it, and `server.py` was fixed in step 4.
4. **Session history and the upload queue (done 2026-12-18, on the Mac with the simulator; 101 UI tests, 141 controller tests):** the app is `ui/oven_sessions/` (`sessions` is the label of Django's own session app). Decisions:
   - **opentorchd writes a session record** beside each log (`session-<time>.json`, `controller/oven/sessionrecord.py`), and updates it at heat-on, READY, each change, heat-off and when the log closes. It holds the `session_uuid` (made at the start, so a repeated upload is safe), the start source (`from` in `start`: KIOSK for a browser on the oven's own computer, LAN for any other, CLI for `ovenctl.py`), and the times as `elapsed_s` of the log plus one wall-clock heat-on time, so a clock jump on the Pi (no clock battery) cannot make the times wrong. The CSV log is not changed, so Register's `reflow/sessionlog.py` still reads it.
   - **The files are the history; the UI database keeps only the upload state** (`Upload`: WAITING, UPLOADED, REFUSED, LOCAL). A record that was never closed and is not the session of opentorchd now was cut short (opentorchd killed, computer stopped): it is uploaded as a FAULT, with heat-off at the last row of its log.
   - **A session is uploaded after its log closes** (after the cool-down). Retries after 1, 2, 5, 10, 30, then every 60 minutes. A 400 or 422 stops the retries ("Refused", with Register's message and "Try again"). Run by `manage.py upload_sessions` from a timer (Phase 5) and "Upload now".
   - **Only sessions with settings from Register are uploaded until step 5.** A session from `ovenctl.py heat --sv` or a TOML file has no paste profile in Register: "Local only".
   - **Every logged-in page sends the heartbeat (safety rule 11),** not only the dashboard: the session history can be open during a session.
   - Also fixed: during heat-on, opentorchd's status now has the new session and profile (before, the previous ones for a few seconds).
   - Not yet: probe passes (`passes` is empty), the waiting count on the Settings page and in the dashboard's top bar.
5. **Tuning (done 2026-12-18, on the Mac with the simulator; 118 UI tests, 142 controller tests):** the app is `ui/tuning/`. Use: "Tuning" in `ui/README.md`. Decisions:
   - **Drafts are kept in the UI database, not in the supervisor** (Jon, 2026-12-18). opentorchd only runs a profile marked `draft`, and `set` changes it (safety rule 12). The profile has `source` `draft:<id>`, `version` = the revision number, and the new field **`paste_id`** (the paste profile's Register id, `oven/profile.py`), so a draft session can be uploaded with `profile_id` and no settings version.
   - **No TOML import** (Jon, 2026-12-18). This replaces the CLI decision of 2026-12-14 under "Tuning on the oven": `ovenctl.py` stays a test tool, and its sessions stay "Local only".
   - **Anyone who can log in may tune** (Jon, 2026-12-18), not only users with a tuning permission in Register.
   - **One open draft for each settings version:** "Tune" opens the one there is.
   - **Save is final for the draft.** Its upload goes before the sessions in each upload round. A 409 or 404 sends it again at once as a new set, "Name (oven, 18 Dec)", with " 2", " 3" when the name is in use; nothing is merged. Register's answer goes into the profile list at once, and "In use" moves to the new version when the old one of its set was in use.
   - Also fixed in opentorchd: a stopped session now has its end reason before the stop's state change publishes a status (a test failed about 1 time in 4 on this race).
   - Not yet: change markers on the dashboard chart, trip limits beside the steppers, a draft that is not based on a version.
6. **The rest of the screens (done 2026-12-18, on the Mac with the simulator; 133 UI tests, 143 controller tests):** Settings with the supervisor's limits, the on-screen keyboard, probe passes (calibration), the wall display and dark mode. Use: "Step 6 screens" in `ui/README.md`. Decisions:
   - **Probe passes are found automatically,** with no Record / End buttons (Jon, 2026-12-18). The UI runs `profile_report.py` (`find_passes`, `analyse` and the new `comparison`) on the session log: a pass is a rise of T1 through 40 °C to 100 °C or more. The operator saves or discards each pass (`ProbePass` in the UI database). A saved pass goes in the session upload's `passes`; a pass saved after its session was uploaded goes alone to `POST reflow/sessions/{uuid}/passes/`, with the same retries and REFUSED rule as sessions.
   - **The wall display needs a login** (Jon, 2026-12-18), but sends no heartbeat, so it does not keep a session alive (safety rule 11). It is the dashboard in view-only form, always dark. It is in the sidebar and in the dashboard's menu.
   - **The limits come from opentorchd:** a new read-only `config` request on the socket gives the `Limits`, the UI timeout, the port, the log folder and the start time. The Settings page shows them; they are not changed from the UI.
   - **The on-screen keyboard shows only for a browser on the oven's own computer** (by the client address 127.0.0.1 / ::1), set by `OPENTORCH_KEYBOARD` (`kiosk`, `always`, `never`). The login page also has tiles for the operators of the last 30 days.
   - **Dark mode is a choice for each user** (`UserPreference`). The dashboard and the wall have the sketch's dark palette; the sidebar pages use dark values of CoreUI's colour variables, because CoreUI 4.3 has no dark theme.
   - Not yet: change markers on the dashboard chart, trip limits beside the steppers, "Ready in about N min", and a pass found live on the dashboard (only the link). The pass upload and the settings upload have not been tried against the real Register. Nothing is tried on the oven.

### Phase 5 steps

Started 2026-12-18. **Decided 2026-12-18 (Jon):** a **Raspberry Pi 5** (on hand), the watchdog relay in the **heater contactor's coil circuit** (safety rule 4), and a **separate data partition** for the data, with a read-only root (then, for step 2, a USB SSD).

1. **Deploy files (done 2026-12-18, on the Mac; not yet tried on the Pi):** `deploy/` with `install.sh`, the systemd units (`opentorchd`, `opentorch-ui`, and timers for `sync_profiles --if-due` and `upload_sessions`, every minute), the configuration templates, `opentorch-manage` and the kiosk scripts. Use: [deploy/README.md](deploy/README.md). Decisions:
   - **Two system users:** `opentorchd` (the only one in `dialout`) and `opentorch-ui`. Both are in the group `opentorch`, which owns the socket and can read the logs. The services are hardened (`ProtectSystem=strict`, write access only to their own data folder).
   - **All data in `/var/lib/opentorch`** (the data partition): `opentorchd.toml`, `ui.env`, the logs and the UI database. The code is a git clone at `/opt/opentorch`, with venvs made on the Pi.
   - **No web server in front of Daphne.** Daphne listens on port 80 (by `CAP_NET_BIND_SERVICE`, not as root). Django's own ASGI static files handler (in `ui/conf/asgi.py`) serves `static/`, so `collectstatic` is not needed, and nothing is written to the read-only root. This is enough for a kiosk and a few browsers.
   - **New UI settings:** `OPENTORCH_ENV_FILE` (the env file, in place of `ui/.env`) and `OPENTORCH_DB` (the database path). `LOGGING` sends warnings and errors to stderr, so they go to the journal with `DEBUG=False`.
   - **`install.sh` refuses to run** while the overlay is on (the install would be lost), and while the oven is HEATING, READY or COOLING (a restart of `opentorchd` sends heat-off). It never overwrites the configuration files.
   - **The kiosk uses `http://127.0.0.1/`,** so the UI sees the touchscreen's browser as local (the on-screen keyboard, start source KIOSK), with Chromium scale 1.5 (1920 x 1200 screen = 1280 x 800 CSS px).
   - **Checked:** both test suites pass on **Python 3.13** (Raspberry Pi OS Trixie), not only 3.14. The UI with `DEBUG=False` under Daphne serves the pages, all static files and the live events, and refuses a wrong Host header. On SIGTERM, `opentorchd` sends heat-off before it exits.
2. **Pi bring-up (at the oven):** Raspberry Pi OS 64-bit with desktop on an **SD card**, the **data on a USB SSD** at `/var/lib/opentorch` (decided 2026-12-18, Jon: the current Raspberry Pi OS grows its root partition at the first boot, and a second partition on the card needs Linux before that boot; the SSD also takes the writes off the card; the services need the mount, `RequiresMountsFor`), the comms check in [pi-check.md](pi-check.md), `install.sh`, the kiosk on the HOWENS touchscreen, and the UI from a browser on the LAN. The open oven tests (the Phase 3 done test, the first session through `opentorchd`, the first session from the UI) can be done on the Pi from here.
   - **Test device (decided 2026-12-18, Jon):** an EDATEC CM4 10.1" panel (ED-HMI2x20-101C, Pi 4 class, 1280 x 800 touchscreen) is used for tests away from the oven, with the simulated oven and no data SSD (`install.sh --test-device --simulated`, kiosk at scale 1; "Test device" in `deploy/README.md`). To keep anything from a test device out of the live Register (a fake session leaked on 2026-12-18): opentorchd marks the records of simulated sessions (`simulated`), which the UI never uploads, and `OPENTORCH_UPLOADS=off` (written by `--test-device`) stops every upload, drafts included. The tests also pass on **Python 3.11** (Bookworm, which EDATEC's firmware is reported on). Under 3.11 one test prints an asyncio message when it closes the event stream; a real Daphne under 3.11 opens and closes the stream cleanly. Not yet set up (2026-12-19): the panel is on loan, its eMMC holds another project's system with no known login, so the eMMC is imaged before it is written; flashing mode was not seen from a Mac over USB-C, so the next try is from a Raspberry Pi. Instead (2026-12-21) a Pi 5 with a 7" 1024 x 600 HDMI screen and a USB memory stick as the data disk was used as the test device: the install, the kiosk, login, the keyboard and a simulated session work (fixes: Chromium on Wayland, Chromium installed by `kiosk-setup.sh`, the keyboard on an autofocus field).
3. **Read-only root:** the overlay on; the data survives a reboot and a power cut; the update procedure works. **Done on the test Pi (2026-12-22),** with two fixes found on the way: overlayroot needs `recurse=0` (else the data disk is overlaid too), and the session files are fsynced (a power cut left them empty). Details in CLAUDE.md, "Our own runs". To repeat on the oven's own Pi with its SSD.
4. **Hardware watchdog (safety rule 4):**
   - Trace the heater contactor's coil circuit (L314 / L316 / L317, the Schneider relays?) and record it in `CLAUDE.md`.
   - Design the circuit: a relay contact, rated for the coil's 230 VAC inductive load, in series with the coil; the relay held on only while pulses arrive (a missing-pulse detector or charge pump, so that a GPIO stuck high or low drops it). Mains wiring: by Jon.
   - `opentorchd` toggles a GPIO from its control loop, so a loop that hangs stops the pulses. On the Pi 5 this needs `gpiod` (libgpiod), because `RPi.GPIO` does not work on the Pi 5. Also systemd's `WatchdogSec` (a hung service is restarted, and the restart sends heat-off) and the Pi's hardware watchdog (a hung kernel reboots the Pi; the GPIO then stops).
   - **Proposal, not decided:** pulses only while HEATING or READY. The relay would then also be a second cut-off, independent of the cards: it covers comms loss, when the heat-off to zone 1 cannot be delivered, and any card that turns on by itself after a stop (safety rule 1).
   - Test: `kill -9` of `opentorchd` while heating: the contactor drops within the set time.
5. **Operator procedure:** start-up, a normal session, a probe pass, shutdown, faults and the E-stop, in strict STE.
6. **Done test:** a production session from the touchscreen with the vendor PC disconnected, the session in Register, and the watchdog test.

## RGB LED strip (issue #3, planned 2026-12-23)

A strip of addressable RGB LEDs (WS2812B "NeoPixel" class) shows the oven state, so that it can be seen across the room. The stack light cannot show it: it is orange in both HEATING and READY (see "Oven states").

### Decisions (planned 2026-12-23, to confirm by Jon)

- **The strip shows status only. It has no safety function.** The stack light, the heater contactor and the cut-off rules do not change. A fault in the strip or its service has no effect on a session.
- **A separate service drives it: `opentorch-leds`.** It connects to opentorchd's socket with `subscribe`, the same as the UI, and sets the LEDs from the state. opentorchd does not change. If the service stops, opentorchd and the UI continue. A `subscribe` does not send a heartbeat (only the UI's logged-in pages do), so the strip cannot keep a session going (safety rule 11).
- **No data, no state.** If the service loses opentorchd (no socket, no event for 10 s), the strip must not continue to show the last state: a green READY that is old is dangerous. It shows the "no data" pattern (below).
- **The service uses only the state, not the zone values,** in the first version. An optional second version adds progress in HEATING (see step 5).

### Patterns

Each state has a colour and a pattern, so that the state is not shown by colour alone (see "Colours" under "Oven states"). The UI's state colours are for a screen; the LED values are set by eye on the real strip (LEDs are much brighter at the dark end, so gamma correction is needed).

| State   | Colour     | Pattern                                                  |
|---------|------------|----------------------------------------------------------|
| OFF     | —          | Off (the oven has no power)                              |
| IDLE    | Dim white  | Steady, low brightness                                   |
| HEATING | Orange     | Slow pulse (about 3 s period)                            |
| READY   | Green      | Steady, full brightness                                  |
| COOLING | Yellow     | A slow chase in the belt direction (entry → exit)        |
| FAULT   | Red        | Flash at 2 Hz (below 3 Hz, the photosensitive limit)     |
| No data | Dim white  | Only the two end LEDs, a slow blink                      |

The brightness is a setting (a strip that is correct in daylight is too bright in a dark room).

### Hardware: options (Jon to decide)

The Pi 5 cannot use the usual `rpi_ws281x` library: its GPIO is on the RP1 chip, and that library uses the PWM/DMA hardware of the older Pis. The options:

| Option                                    | For                                                                                     | Against                                                                         |
|-------------------------------------------|-----------------------------------------------------------------------------------------|---------------------------------------------------------------------------------|
| **A. Pi 5 SPI (MOSI, GPIO 10)**           | No more parts than a level shifter. The SPI driver makes the timing, not the CPU.       | A level shifter (3.3 → 5 V, e.g. 74AHCT125) and a cable from the Pi to the strip. |
| **B. A small board on USB (e.g. ESP32)**  | The timing and the patterns are in the board; it can show "no data" by itself if the Pi stops sending. | Firmware to write and keep; one more device.                                    |
| **C. WLED on the network**                | A ready-made controller, no firmware.                                                    | Depends on the network; a status light should not need Wi-Fi.                   |

**Recommended: A**, with the strip near the Pi. B is better if the strip must be far from the Pi, or if Jon wants the "no data" display to work also when the Pi has stopped. In all options the strip needs its own 5 V supply: a WS2812B LED takes up to about 60 mA at full white, so 60 LEDs can take 3.6 A. The brightness setting keeps the real current much lower.

Also for Jon: the strip length and the LED type (WS2812B RGB, or SK6812 RGBW for a cleaner white), and where it goes on the oven (along the top of the cover, visible from both ends of the room?).

### Steps

1. **Decisions:** the hardware option, the strip, the position (Jon).
2. **Service, on the Mac:** `controller/opentorch_leds.py` (or a `leds/` folder). Two parts: a pure function from (state, time) to a list of LED colours, tested without hardware; and an output (SPI, or the board on USB), with a fake output for the simulator. Tests: each state's pattern, the "no data" timeout, a reconnect after opentorchd restarts.
3. **Deploy:** `deploy/systemd/opentorch-leds.service` (own system user in the group `opentorch` for the socket, and `spi` or `dialout` for the output; hardened as the other units), an `install.sh` option, the settings (length, brightness, LED type) in `/var/lib/opentorch/leds.toml`, and the README.
4. **Test on the test Pi** with the simulated oven: every state, a `systemctl stop opentorchd` (the strip goes to "no data"), a `kill -9` of the LED service (opentorchd and the UI continue).
5. **Optional, later:** progress in HEATING (the part of the strip that is lit = the part of the zones already in the READY band), and the chime events (READY, fault) as a short pattern.

## Hardware to get

- A **USB-RS232 adapter with a genuine FTDI chip** (FT232R or similar) and a real RS-232 transceiver (MAX3232 class, ±5 V or more), with DTR and RTS wired to the DE9. The vendor PC's adapter failed on the 7N2 baud switching (R2 in `vendor-software-issues.md`), so avoid PL2303 and cheap clones.
- Spare / fallback: a **genuine FTDI USB-RS485 adapter** with hardware direction control (TXDEN). See "Bus connection".
- A Raspberry Pi 4 or 5, and a 10" HDMI or DSI touchscreen. **Display ordered 2026-12-14:** HOWENS 10" 1920 × 1200 HDMI touchscreen (see "Screen sizes" under the UI design).
- Later: a relay module (or a dedicated watchdog relay) for the hardware watchdog.
- Later (issue #3): an addressable RGB LED strip, its 5 V supply, and a 3.3 → 5 V level shifter (or a small USB board); see "RGB LED strip".

## Bus connection (decided 2026-10-29)

**Chosen: FTDI USB-RS232 adapter into the oven's existing external DE9.** The HEXIN RS-232↔RS-485 converter in the chassis stays as it is. The controller (MacBook for Phases 0–3, then the Pi) uses the same cable.

Why:

- **No changes to the oven wiring.** To go back to the vendor PC, move the cable.
- **The HEXIN path is proven.** It has handled the 2400 ↔ 9600 7N2 switching for about 12 years. The Session 9 crashes happened inside the vendor PC (adapter and driver), not on the bus.
- **The FTDI Linux/macOS driver is reliable** with 7-bit/2-stop framing and fast baud changes. On the Pi, use the `/dev/serial/by-id/usb-FTDI_…` name so the device name does not change.
- **Echo is handled.** If the HEXIN returns our own bytes on the RS-232 side, `Bus.detect_echo()` finds this at start-up and strips the echo.

Points to check in Phase 0:

- **HEXIN power (inferred port-powered).** It probably takes power from DTR/RTS. pyserial asserts both when it opens the port, so the code must not drop them. A weak-output adapter could starve the converter. Symptoms would be missed or corrupt replies.
- **Turnaround.** The fastest card reply seen was 1.6 ms after the request. The vendor software received every reply through the HEXIN, so its automatic direction control releases the bus fast enough at 2400 baud. Confirm that there are no missing replies over the 10-minute run.
- **Only one master.** Unplug the vendor PC's cable from the DE9 before you connect the controller.

**Fallback (only if the HEXIN gives trouble):** connect a genuine FTDI USB-RS485 adapter (A/B/GND) to the HEXIN's 3-way terminal, where the Saleae tap goes now, and disconnect the HEXIN's RS-485 side. The FTDI chip switches the transmitter itself, so there is no echo and the turnaround is exact. The cost is one wiring change inside the chassis.

**Not chosen: Pi UART + RS485-TTL module.** Cheap auto-direction modules set the turnaround with an RC time constant that is often marginal at 2400 baud, and GPIO direction control from Linux has unreliable timing. It also ties the Pi ground directly to the bus with no isolation, and needs the PL011 UART (the mini-UART cannot do 2 stop bits) freed from the console and Bluetooth.

## Repository layout (proposed, revised 2026-12-13)

```
controller/                 supervisor: no web framework
  probe.py                  Phase 0 script
  oven/bus.py               serial port, framing, baud switching (exists)
  oven/devices.py           ZoneCard, SensorCard, Vfd (exists)
  oven/supervisor.py        state machine, safety (exists), profiles, heartbeat
  oven/sessionlog.py        CSV session log (exists)
  oven/server.py            opentorchd: socket server (JSON lines)
  oven/client.py            socket client, used by ovenctl and the UI
  ovenctl.py                command line (exists; becomes a socket client)
  tests/                    includes the simulator fake_oven.py (exists)
ui/                         opentorch-ui: Django project
  manage.py, conf/
  core/                     login (RegisterAuthBackend), DeviceSettings, register_client
  operator/                 operator view, SSE relay, heartbeat, start/stop
  profiles/                 Register profile cache and sync
  sessions/                 session history and the upload queue
  templates/, static/       CoreUI layout; CSS, JS, icons, Chart.js (no CDN)
deploy/                     systemd units, kiosk set-up
tools/decode_capture.py     bus capture decoder (exists)
```

The UI imports only `oven/client.py` from `controller/`, never the bus or supervisor code.

The project is a git repository (since 2026-10-28).

## Open items that affect the design

- ~~**Zone → physical heater map**~~ **Done 2026-11-03:** top T1–T4 = zones 1, 3, 5, 7, zone 9 = top convection zone over B5–B7; bottom B1–B7 = zones 2, 4, 6, 8, 10, 11, 12 (table in `CLAUDE.md`, "Heater layout").
- **Conveyor speed calibration:** T (minutes) ↔ F (Hz). Known points: T 20 → 5.51 Hz in the UI, and the DB `TimeP` table (4 Hz → 1815 s … 10 Hz → 360 s). Confirm against the belt speed.
- ~~**How a broken thermocouple reports**~~ **Answered for sensor cards (2026-11-03):** OUT drops to 0 at once and PV climbs to about 1360 over about 10 s, so detect an open input from OUT = 0 or PV > 400, not from PV alone. Not yet seen on a zone card (check in Phase 1, with heat off). The card's PV is filtered (a few seconds' lag), which the over-temperature rules must allow for.
- **Profile sensor third word = 375:** meaning unknown.
- **Zone 1 reads low when cold** (11 °C against 16–22 °C) but tracked normally when hot.
- **What drives the red lamp / buzzer** (the "Alarm Area" card, zone 2, AL2?). Needed if the controller should sound an alarm.

## Controller platform: Raspberry Pi (decided 2026-11-24)

**Decided 2026-11-24: Raspberry Pi with a browser UI, as in the architecture above (the UI framework and process split changed on 2026-12-13; the platform did not). The ESP32-P4 trial is not done.** The key question below was answered by the user: OpenTorch is for our own oven. It will be published in case others find it useful, but other users are unlikely and may never exist, so **optimise for our use**. The strongest argument for the ESP32-P4 (one board that other R350 owners can flash) therefore carries little weight. The look and the kiosk set-up from the Testomatic projects (see "UI design") also carry over to the Pi only. The Pi gets a read-only root filesystem (overlay filesystem) against power-loss damage, and the hardware watchdog (safety rule 4) as planned. The analysis below is kept as the record.

**Raised 2026-11-16.** The plan above assumes a Raspberry Pi with a browser UI. The alternative was a microcontroller with a built-in touchscreen, for example the Waveshare ESP32-P4-WIFI6-Touch-LCD-8 (8" 800 × 1280 MIPI-DSI, capacitive touch, 32 MB flash, 32 MB PSRAM, TF slot, ESP32-C6 for Wi-Fi 6 / BLE, metal case, about US$83, rated 0–60 °C, no RS-485 port). It was to be reviewed before any Phase 4 work started, because Phase 4 (then planned as FastAPI + web UI; Django since 2026-12-13) is the first platform-specific work. **Reviewed and closed 2026-11-24 (see above).** Phases 0–3 are not affected: the protocol knowledge, safety rules and supervisor logic carry over to either platform, and the Python simulator and decoder stay useful as test tools.

**For the ESP32-P4:**

- The load is small: 2400 baud, 16 devices, a poll round of about 2.4 s, and the PID runs on the cards. A microcontroller does this easily and with more predictable timing than Linux.
- **Better serial path.** The ESP32 UARTs do 7N2 and fast baud changes natively, with no USB adapter or driver (the vendor PC's adapter driver caused the Session 9 crashes). The UART's RS-485 half-duplex mode drives the transceiver enable in hardware, which removes the turnaround-timing objection that ruled out "Pi UART + RS485-TTL module" (see "Bus connection"). An isolated transceiver (e.g. ADM2587E) on the HEXIN's 3-way terminal would also remove the HEXIN and the DE9 cable from the chain.
- **Simpler safety.** On-chip hardware watchdog, no OS updates, no kiosk browser to hang. The Phase 5 watchdog relay becomes one GPIO toggled by the main loop.
- Instant boot and no Linux filesystem to damage on power loss. (Boot time matters little: the oven needs 40–60 min to warm up. Surviving power loss is the real gain.)
- **Easier for other R350 owners.** One board to flash is easier to reproduce than a Pi set-up. This is the strongest argument if OpenTorch is meant for others. For our one oven it is much weaker.
- Issues #2 (MQTT) and #3 (RGB LED strip) suit either platform; the ESP32 drives a NeoPixel strip directly (RMT peripheral).

**Against, and how large each item really is:**

- **Storage is smaller than it looks.** A profile is 12 SVs and a belt speed (tens of bytes): NVS or LittleFS on the 32 MB flash, both safe through power loss. A 30-minute session log at the current poll rate is about 750 rows × ~100 bytes ≈ 75 KB, so hundreds of sessions fit in flash, and they can be downloaded over Wi-Fi. **Trap:** FAT on an SD card is *more* likely to be damaged by a power cut than ext4 on a Pi. Logging to the TF card would lose the "no filesystem to damage" advantage, so log to LittleFS or over the network.
- **The UI is the real cost.** A touch UI with zone tiles and a live chart is clearly more work in LVGL than in HTML/JS, and every change means a rebuild and a reflash. Remote viewing is possible (a small web page served over the C6's Wi-Fi, with live updates over WebSocket) but it is a second UI to maintain.
- **Slower development loop:** build, flash and debug on the device instead of running Python against the simulator. Keep the supervisor in plain C/C++ with no hardware dependencies, so its unit tests can run on the Mac against a simulator.
- **Hardware:** no RS-485 port on the board (use the 40-pin header and our own transceiver). If the HEXIN stays, it is probably powered from DTR/RTS, which a MAX3232 interface would need to drive. Do not mount the board on a hot panel (the same applies to a Pi).
- **Porting effort is modest:** about 1,900 lines of Python in all, of which `bus`, `devices` and `supervisor` (about 750) are the controller logic.
- Cost (about US$83 against AU$250–350 for a Pi 5, a 10" screen and accessories) is not significant for one oven.

**The cheaper fix if power-loss damage is the main worry:** keep the Pi with a read-only root filesystem (overlay filesystem, a `raspi-config` option). A hardware watchdog (safety rule 4) is needed on either platform, because the cards keep heating at their last command if the controller dies.

**Process as suggested on 2026-11-16 (superseded by the decision above):** finish Phase 3 in Python; a 2–3 day ESP32-P4 trial (bus layer port, Phase 0 done test, LVGL mock-up of the zone tiles); switch only if the trial went smoothly and builds by other R350 owners were a goal, otherwise stay on the Pi with a read-only root.

**The key question was:** is OpenTorch meant to be built by other R350 owners, or only to run our oven? **Answer (2026-11-24): only our oven, shared openly in case it is useful to others.**
