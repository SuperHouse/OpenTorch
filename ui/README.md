# OpenTorch UI

The browser UI of the OpenTorch reflow oven controller: a Django project, built like
testomatic-ui, and a satellite of SuperHouse Register. Operators log in with their Register
accounts. It has the operator view (the Dashboard), the paste profiles synced from Register,
the session history with the uploads to Register, and tuning on the oven.

The UI does not touch the serial port. The supervisor (`opentorchd`, in `../controller/`) owns
the port, and the UI talks to it only through `controller/oven/client.py`. The design is
in `../replacement-plan.md` ("UI design", "Screens" and "Register integration").

## Status (2026-12-28)

In use on the test Pi with the real oven since 2026-12-27 (`../deploy/README.md`). Phase 4,
steps 1 to 6: the skeleton, the profile sync from Register, the operator view, the
session history with the uploads to Register, tuning, and the rest of the screens (settings
with the supervisor's limits, the on-screen keyboard, probe passes, the wall display and dark
mode).

- One layout for every page (issue #5, 2026-12-22): the dashboard's top bar in the state
  colour, with the live state, the operator's name and avatar and the clock, and its menu
  (`core/partial-op-bar.html`, `static/js/opbar.js`). Profiles, Logs, Probe pass and Settings
  use `core/base-op.html`, with their CoreUI parts in the dashboard's look
  (`static/css/page.css`). The Testomatic sidebar is gone.
- Login through Register, with the offline fallback, from the shared package
  `register-satellite`.
- The settings page: profile sync interval, belt speed calibration, heater ratings, base load
  and electricity price (see "Power and cost" below), time zone and the two chimes. The Register URL and API key are shown read only.
- The Profiles page and the sync from Register (see "Profiles" below).
- The operator view at `/` (see "Operator view" below).
- The Session history page and the upload queue (see "Session history" below).
- Tuning: drafts, revisions, changes during a session, and "Save as version" to Register
  (see "Tuning" below).
- The Settings page with the Register state, the supervisor's limits and the system facts,
  probe passes, the wall display, the on-screen keyboard and dark mode (see "Step 6 screens"
  below).
- All front-end files are kept in `static/vendor/` (no CDN). See its README.

Changed since then:
- The chart shows the last 30 minutes in every state, from opentorchd's history (issue #7,
  2026-12-22).
- Zone tiles: the border is orange while a heating zone is more than the READY band (10 °C)
  from its SV, and green inside it (issue #10, 2026-12-28); the temperature is in the middle
  of the tile (issue #11, 2026-12-28).
- One login no longer logs out the same user's other browsers (`register-satellite` 0.1.1,
  2026-12-28), and the count of open UIs counts each browser login once.
- Probe passes skip the readings just after the probe is plugged in again, and a pass ends
  when T1 falls below 100 °C after its peak (2026-12-28; see "Probe passes" below).
- The estimated power is in the top bar, and the energy and cost of each session are on the
  Logs page (issue #12, 2026-12-30; see "Power and cost" below).

## Set-up on the Pi

See `../deploy/README.md`: `install.sh`, the services, the kiosk and the read-only root.
On the Pi, the settings are in `/var/lib/opentorch/ui.env` (`OPENTORCH_ENV_FILE`), and the
database is on the data partition (`OPENTORCH_DB`). Run management commands there with
`opentorch-manage <command>`.

## Set-up on a development Mac

From the `ui/` folder:

```sh
python3 -m venv .venv
xattr -w com.dropbox.ignored 1 .venv
.venv/bin/pip install -r requirements.txt
cp .env.template .env          # then set SECRET_KEY, and the Register URL and key
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser   # a local admin account that works without Register
.venv/bin/python manage.py runserver         # http://127.0.0.1:8002/ (Daphne, see below)
```

- **The venv is per machine.** The `xattr` line keeps it out of Dropbox, as for
  `controller/.venv`. Do it before Dropbox uploads the venv. Never copy a venv between the Macs.
- The dev server uses port 8002, so that Register (8000) and testomatic-ui (8001) can run at
  the same time.
- **`runserver` is Daphne's (ASGI), not Django's.** The live readings come as Server-Sent
  Events from an async view. Under WSGI Django collects such a stream into one list, so the
  page would never get an event. On the Pi the UI also runs under Daphne (Phase 5).
- To work on `register-satellite` at the same time, install it from its folder in place of
  the git tag:
  `.venv/bin/pip install -e "$HOME/Dropbox/src/Testomatic-projects/register-satellite[django]"`

## Log in

- With `REGISTER_API_URL` and `REGISTER_API_KEY` set, log in with a Register account (staff).
  The key is the oven's API key from its page in Register (Reflow > Ovens).
- When Register cannot be reached, or has an error (5xx), an operator who logged in once through
  Register can still log in with the same password. When Register rejects the login, that password
  does not work (`register-satellite` 0.1.2, 2026-12-30; before, it did).
- The login page tells when Register refused the oven's API key, had an error, or could not be
  reached, and not only that the password is wrong.
- A local account made with `createsuperuser` works without Register. Only a superuser sees
  the Admin link.

## Profiles

The oven keeps a local copy of what Register gives it: the oven and its type (zones, limits),
and the latest SAVED version of each set of oven settings for its type, with its paste profile
and target curve (`GET reflow/oven/` and `GET reflow/settings/`, see `register/API.md`). The
oven runs from this copy, so it works when Register cannot be reached.

- **Sync:** `.venv/bin/python manage.py sync_profiles`, or "Update now" on the Profiles page.
  On the oven, run it once at start-up, and from a timer every 5 minutes with `--if-due`: it
  then syncs only when the interval in Settings (15 minutes, 1 hour, or at start-up only) has
  passed. The systemd units come in Phase 5.
- **A failed sync changes nothing.** The page shows the error, and the oven keeps the profiles
  that it has.
- **Nothing is deleted.** A SAVED version never changes, so a sync only adds versions. A
  version that is no longer in Register's list (an older version, or a set deleted in
  Register) is kept, because sessions can name it, but it is not shown.
- **Checks:** a version that the oven cannot run (another oven type, the wrong number of SVs,
  an SV or belt speed outside the oven type's limits, a target curve that is not the five
  points START, HEAT, SOAK, SPIKE, COOL with times going up from 0 s) is not used, and the page
  lists it. The supervisor checks the SVs again against its own limits before it heats.
- The belt speed shows in mm/min too when the belt calibration is set in Settings.

## Operator view

The page at `/`, after login. It is the screen at the oven (1280 x 800 CSS px), and it also
works in a browser on the LAN. Below 1200 px the columns stack, and on a phone the zone tiles
scroll sideways. The design is under "Screens" in `../replacement-plan.md`.

- **Top bar:** the oven state fills the bar in its colour (OFF, IDLE, HEATING, READY, COOLING,
  FAULT; NO SERVICE when opentorchd does not answer). Then a message, the Register status, the
  number of open UIs, the operator and the clock (time zone from Settings).
- **Action button:** Start heating, Stop heating, or Acknowledge after a fault. Stop is never
  disabled. Start needs a chosen profile.
- **Profile card:** the chosen profile with its target curve, and the oven settings. Choose
  the profile on the Profiles page ("Use this profile"). The choice is for the oven, not for
  each operator: the next Start on any page uses it. While a session runs, the card shows the
  profile of the session.
- **Zone tiles** in the layout of the oven (top row, belt, bottom row), with PV, SV and the
  heater output. Tap a tile to show its SV line on the chart.
- **Chart:** the zones and the probes T1 to T4 for the last 30 minutes. When the page opens,
  the history comes from the session log (`/oven/history/`).
- **Safety rule 11:** the page sends a heartbeat every 15 s. Only a logged-in page counts,
  and each browser login counts once (all its tabs together).
  With no heartbeat for 5 minutes, opentorchd stops the session. "Log out" during a session
  asks first, and the login page tells when the session will stop.
- **While heating,** the chosen profile and the settings cannot be changed.

Settings in `.env`:

- `OPENTORCH_SOCKET`: the socket of opentorchd. Empty: the same default as `ovenctl.py`
  (`/run/opentorch/supervisor.sock` on the Pi, `~/.opentorch/supervisor.sock` on the Macs).
- `OPENTORCH_LOG_DIR`: the session logs, for the session history (Logs page). Empty: `../controller/logs`.

**Run it with the simulator** (no oven needed). In one terminal, from `controller/`:

```sh
.venv/bin/python opentorchd.py --fake
```

In a second terminal, start the UI (`manage.py runserver`) and open http://127.0.0.1:8002/.
The fake oven heats at about 0.5 °C/s, so a session gets to its SVs in a few minutes.

**Browser connection limit:** each open page keeps one connection for its events. Over plain
HTTP a browser opens at most 6 connections to one server, so the seventh page from the same
browser does not load until one is closed. This does not affect the kiosk (one page).

## Session history

The page at `/sessions/`: the sessions, newest first, with the filters All, Faults and Not
uploaded. The selected session shows how it ended, its facts (operator, where it was started
from, heat-on and heat-off, time to READY, belt, SVs, bus misses), a chart of the whole session
with markers, a link to its CSV log, and its upload state.

- **The files of opentorchd are the history.** For each session, opentorchd writes the CSV log
  and a record beside it (`session-<time>.json`, see `controller/oven/sessionrecord.py`). The
  UI database only keeps the upload state. Logs from before 18-Dec-2026 have no record and are
  not listed.
- **A session that was cut short** (opentorchd killed, or the computer stopped) has a record
  that was never closed. It is shown as a fault, with heat-off at the last row of its log.
- Every page under the top bar sends the heartbeat (safety rule 11), so the history can be read
  during a session. Every page asks before a log-out while the oven heats.

**Uploads to Register** (`POST reflow/sessions/`, see `register/API.md`):

- A session is uploaded when it has ended **and** its log is closed (after the cool-down), with
  the log file. Register knows it by the `session_uuid` that opentorchd made at the start, so
  a second upload of the same session does no harm.
- Sessions with settings from Register, and sessions of a draft, are uploaded. A session
  from `ovenctl.py heat --sv` or a TOML file has no paste profile in Register: "Local only".
- **Saved drafts go first** in each upload round (see "Tuning"), because Register must have a
  version before a session can name it.
- **Run it from a timer, every minute:** `.venv/bin/python manage.py upload_sessions`. The
  systemd units come in Phase 5. "Upload now" on the page does the same at once.
- No answer, or an error such as 401, 403 or 500: the session waits 1, 2, 5, 10, 30 and then
  every 60 minutes before the next try. **400 or 422: Register refused the values,** and the
  oven does not send them again by itself. The page shows Register's message and a "Try again"
  button for when the cause is fixed.
- Nothing is deleted from the oven after an upload.
- **A session of the simulated oven** (`opentorchd.py --fake`) is never uploaded: its record
  says `simulated`, and it is "Local only" (since 2026-12-18).
- **`OPENTORCH_UPLOADS=off`** in `.env` turns off every upload to Register (sessions, probe
  passes, saved drafts), for a test device. They wait, and "Upload now" says that uploads are
  off. Login and the profile sync still use Register.
- Saved probe passes go with their session (`passes`). A pass saved after its session was
  uploaded goes alone to `POST reflow/sessions/<uuid>/passes/`, with the same retries.

## Tuning

The UI names the session history "Logs" and the operator view "Dashboard"; the code and these
notes keep the older names.

"Tune" on the Profiles page makes a **draft**: a copy of the selected settings version, kept in
the UI database on the oven only (`tuning/`). If the version already has an open draft, "Tune"
becomes "Continue tuning". Anyone who can log in may tune. The open drafts, and the saved ones
that are not yet in Register, are listed under the profiles.

The Tune page (`/tune/<id>/`) is the dashboard with the draft card in place of the profile card:

- **Tap a zone, then −5, −1, +1 or +5** to change its SV; −0.1 Hz and +0.1 Hz change the belt.
  A waiting change is purple on its tile and in the bar at the foot of the page. "Undo
  changes" drops them; **"Apply as rev N"** makes them a new revision.
- **Start heating** runs the draft (rev N). opentorchd gets it as a draft profile
  (`source` `draft:<id>`, `version` = the revision, `paste_id` = the paste profile's Register
  id).
- **During a session of this draft, "Apply" changes the oven at once** through opentorchd's
  `set` (safety rule 12). The supervisor checks each change; if it refuses one, there is no new
  revision, and the page shows why. A zone cannot be turned on or off during a session. The
  revision list marks the revisions made during a session.
- **Save as version** (with notes) ends the draft and queues it for Register. It goes with the
  next upload round (`manage.py upload_sessions` or "Upload now" on the Logs page) to
  `POST reflow/settings/`, as the next version of its set.
  - 409 (Register has a newer version of the set, or the name is in use): it goes again at
    once as a new set, "Name (oven, 18 Dec)", then "… 2", "… 3".
  - 404 (the set was deleted in Register): a new set, not based on a version.
  - 400 or 422: refused, with Register's message and "Try again" on the Tune page.
  - No answer: the same retries as for sessions.
  - Register's answer, the new version, goes into the profile list at once. The older
    versions of its set leave the list, and if the set was "In use", the new version is.
- **Discard** ends an open draft. It is refused while the draft's session runs.

## Step 6 screens

**Settings** (`/settings/`). The right column shows:

- **Register:** the connection, the last profile sync, the number of uploads that wait, the
  URL and the API key (read only), and "Sync now".
- **Safety limits:** the supervisor's limits, read from opentorchd (`config` request on the
  socket). They are set in the controller, not here. With no service, the card says so.
- **System:** the serial adapter, the software version, when opentorchd started, the number
  of session logs and the free disk space, and the link to the wall display.

**Power and cost** (issue #12). Settings has a rating in W for each zone's heaters, a base load
in W for the rest of the oven (blowers, belt drive, electronics), and one electricity price in
$/kWh. There are no time-of-day tariffs, only a price list with dates (below).

- **The power is an estimate, not a measurement.** The cards report only the heater output in %,
  so the power of a zone is its output × its rating.
- **Top bar:** the power now. The zones count only while the oven heats. In IDLE, COOLING and
  FAULT it is the base load. In OFF and with no service it is "–".
- **Logs page:** the energy of each session, and its cost when a price is set. The heaters count
  from heat-on to heat-off, and the base load from heat-on to the end of the log (with the
  cool-down).
- **Power chart** on the Logs page, under the temperatures and on the same time axis: the total
  and the base load. Each point is the mean of at least 5 s, so the area is the energy.
- **Price list** (`/settings/prices/`, "Edit the price list" in Settings): each price has a time
  from which it applies. The cost of a session uses the price of its own time, so a new price
  does not change old sessions, and a session that goes over a price change uses both. A new price in
  Settings starts at that minute. The first price has no time: it covers every earlier session.
  To correct a wrong price, change its row in the list. A price can also start in the future.
- The page calculates the energy, cost and chart from the session log each time. The ratings and
  the base load have no history: a correction also corrects the old sessions. The figures are not
  sent to Register.
- The default of 625 W for each zone is from the markings on the plates (250 + 125 + 250 W). The
  rating of Z9 is not confirmed. The default base load is 0 W: set it from a measurement.

**Probe passes** (calibration). Nobody records a pass by hand (Jon, 2026-12-18): the UI finds
each pass in the session log by itself, with the code of `controller/profile_report.py`. A pass
is a rise of probe T1 through 40 °C that reaches 100 °C or more. It ends when T1 falls below
100 °C after its peak (`END_C`; the board leaves the oven at about 100 °C and then cools slowly
on the conveyor). A new pass needs T1 below 40 °C first. The readings of 20 s after an open
probe are skipped (the card's filter comes down from about 1360 °C when the probe is plugged
in again).

- Open them from "Probe passes" on the Logs page, or from the link on the Probes card of the
  dashboard during a session (`/sessions/<log>/passes/`).
- The page shows the chart of the pass against the target curve of the paste profile, and a
  table of the measures (ramp, soak, time above liquidus, peak, 40 °C to peak, cooling) with
  the target and the difference. For a draft session it names the revision that ran.
- **Save** or **Discard** each pass. Only a complete pass (the probe below 100 °C after its
  peak, or the session ended) can be saved. A saved pass goes to Register (see "Session
  history"). An uploaded pass cannot be changed.

**Wall display** (`/wall/`, "Wall display" in the menu): the
dashboard for a large screen, dark, with no buttons. It needs
a login (Jon, 2026-12-18), but it **sends no heartbeat**: a wall display alone does not keep a
session alive (safety rule 11).

**On-screen keyboard:** the kiosk has no keyboard, so the pages show their own keyboard on a
text field (a number pad on number fields). Set `OPENTORCH_KEYBOARD` in `.env`:

| Value    | Keyboard shown                                                          |
|----------|-------------------------------------------------------------------------|
| `kiosk`  | Only for a browser on the oven's own computer (127.0.0.1). The default. |
| `always` | On every browser (for tests on a Mac).                                  |
| `never`  | Never.                                                                  |

The login page also shows the operators of the last 30 days as tiles: a tap fills in the
email address.

**Dark mode:** the moon button in the top bar. The choice is kept for each user. The dashboard
and the wall have a full dark palette. The other pages use the same palette through CoreUI's
colour variables (`static/css/page.css`), because CoreUI 4.3 has no dark theme.

## Tests

```sh
.venv/bin/python manage.py test
```

The tests need `SECRET_KEY`, from `.env` or the environment.

- The tests never use a real opentorchd or the real Register: the test runner sets
  `OPENTORCH_SOCKET` and `OPENTORCH_LOG_DIR` to a new folder in `/tmp`, and
  `REGISTER_API_URL` to an address that never answers, whatever `.env` has.
- The operator view tests start opentorchd with the fake oven in the test process. They need
  pyserial: `.venv/bin/pip install -r requirements-dev.txt`. Without it they are skipped.
