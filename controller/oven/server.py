"""opentorchd: the supervisor as a service with a Unix socket.

Two threads:
  - The control loop (Service.serve, the main thread) owns the Supervisor, and
    with it the serial port. Nothing else touches them.
  - The socket server (SocketServer, asyncio) talks to the clients. It hands
    commands to the control loop through a queue, and answers `status` and
    `heartbeat` itself, so they never wait for the bus.

Protocol: one JSON object per line, in both directions. A request has "cmd",
and "id" if the client wants it back in the reply. A reply has "ok", and
"error" when ok is false.
  status                        {"status": {...}}, see Service._snapshot
  config                        {"config": {...}}: the limits, the no-UI timeout,
                                the port and the log folder, read only
  history                       {"history": {...}}: the zone and probe PVs of
                                the last 30 minutes, in every state; see
                                history.py
  start {profile, user, from}   profile: see profile.py. from: "KIOSK", "LAN"
                                or "CLI" (the default), for the session record
  set {zones, belt_hz, version, user}
                                change the session that is going on, only if its
                                profile has draft = true. zones: {"11": 250},
                                only the SVs to change. version: the new
                                revision of the draft, for the records
  stop {user}                   heat off; any client, any state, always sent
  reset {user}                  acknowledge a fault
  belt {hz, user}               run or stop (0) the belt by hand, IDLE only
  heartbeat {client}            a logged-in page or a CLI session is open
  subscribe                     from now on this connection also gets events
Events have "event" instead of "ok":
  poll {status}                 after every poll round
  state {old, new, why, fault}
  log {time, text}
"""

import asyncio
import dataclasses
import json
import os
import queue
import socket
import stat
import threading
import time
import traceback
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path

from .history import History
from .profile import Profile
from .sessionlog import Log
from .sessionrecord import Record
from .supervisor import Refused, State

# The port name of the simulated oven (opentorchd.py --fake). Its sessions are marked
# simulated in their records, so that the UI never uploads them to Register.
SIMULATED = "simulated oven"

CLIENT_SEEN_S = 90          # a client counts as open this long after a heartbeat
MAX_BACKLOG = 1_000_000     # bytes a slow subscriber may be behind
MAX_LINE = 65536


class Service:
    """The control loop around one Supervisor."""

    def __init__(self, sup, log_dir, ui_timeout=300, period=2.0, out=print):
        self.sup = sup
        self.log_dir = Path(log_dir)
        self.ui_timeout = ui_timeout
        self.period = period
        self.print = out
        self.publish = lambda event: None       # set by SocketServer
        self.alive = lambda: True               # false: the socket server has died
        self.requests = queue.SimpleQueue()     # its put() is safe in a signal handler
        self.quit = False
        self.profile = None
        self.session = None                         # facts of the current or last session
        self.session_log = None                     # path while a session is logged
        self.record = None                          # sessionrecord.Record of the session
        self._stop_wanted = threading.Event()
        self._misses_before = 0
        self._unknown = True                    # what the cards were told is not known
        self._lock = threading.Lock()           # for the two fields below
        self._clients = {}                      # heartbeat client -> last seen
        self._last_beat = time.monotonic()
        self.started = _now()
        self.history = History([z.name for z in sup.zones] + [s.name for s in sup.sensors])
        sup.out = self._out
        sup.on_state = self._on_state
        self.snapshot = self._snapshot()

    # --------------------------------------------- called from other threads

    def config(self):
        """What the `config` request gives: the limits and settings the service runs with,
        read only (the UI's Settings page shows them; nothing on the socket changes them)."""
        return {
            "limits": dataclasses.asdict(self.sup.limits),
            "ui_timeout_s": self.ui_timeout,
            "port": getattr(self.sup.bus, "port_name", None),
            "log_dir": str(self.log_dir),
            "started": self.started,
            "pid": os.getpid(),
        }

    def submit(self, cmd, request):
        """Queue a command for the control loop. The Future gets the reply."""
        fut = Future()
        self.requests.put((cmd, request, fut))
        if cmd == "stop":
            self._stop_wanted.set()             # after put(): see _handle_requests
        return fut

    def heartbeat(self, client):
        with self._lock:
            self._clients[client] = self._last_beat = time.monotonic()

    def shut_down(self, *_):
        """Also the signal handler."""
        self.quit = True
        self.requests.put(None)                 # wake the loop

    # ----------------------------------------------------------- the loop

    def serve(self):
        """Run until shut_down(). Every way out sends heat-off (unless the
        oven has no power)."""
        due = time.monotonic()
        try:
            while not self.quit:
                if not self.alive():
                    raise RuntimeError("the socket server has died")
                self._handle_requests(due - time.monotonic())
                if not self.quit and time.monotonic() >= due:
                    due = time.monotonic() + self.period
                    self.tick()
        finally:
            self.quit = True
            if self.sup.state is not State.OFF:
                self._finish("service stopped", "opentorchd stopped")
            if self.sup.belt is not None:
                self._out("the conveyor is left running; opentorchd stops it once the oven "
                          "is cool when it runs again")
            self._end_log()
            while True:
                try:
                    item = self.requests.get_nowait()
                except queue.Empty:
                    break
                if item:
                    self._reply(item[2], error="opentorchd is stopping")

    def tick(self):
        sup = self.sup
        readings = None
        try:
            readings = sup.step(abort=lambda: self._stop_wanted.is_set() or self.quit)
            if readings is None:
                return
            if sup.bus_silent:
                self._unknown = True
            elif self._unknown:
                self._unknown = False
                sup.take_over("oven found powered")
            self._check_heartbeat()
        except Exception as e:
            # a bug must not leave the oven heating with nobody in control
            traceback.print_exc()
            sup.trip(f"internal error: {e!r}")
        if readings is not None:
            try:
                self.history.add(readings)
            except Exception:
                traceback.print_exc()       # only the chart: never a fault
        if not sup.heating and (sup.state in (State.IDLE, State.OFF) or self._cold()):
            self._end_log()
        self.snapshot = self._snapshot()
        self.publish({"event": "poll", "status": self.snapshot})

    def _cold(self):
        """A latched fault, with nothing left to cool or to turn off."""
        sup = self.sup
        return not sup.pending_off and sup.belt is None and sup._cooled(
            {z.zone: sup.last.get(z.name) for z in sup.zones})

    def _check_heartbeat(self):
        """Safety rule 11: nobody is watching, so stop the session."""
        if self.sup.heating and self._beat_age() > self.ui_timeout:
            self._finish("no UI", f"no UI for {self.ui_timeout / 60:g} min")

    def _beat_age(self):
        with self._lock:
            return time.monotonic() - self._last_beat

    # ----------------------------------------------------------- commands

    def _handle_requests(self, wait):
        # Cleared before the queue is read, so a stop that comes in from here
        # on is either read below or aborts the next poll round.
        self._stop_wanted.clear()
        items = []
        try:
            items.append(self.requests.get(timeout=max(0.0, wait)))
            while True:
                items.append(self.requests.get_nowait())
        except queue.Empty:
            pass
        items = [i for i in items if i]
        stops = [k for k, i in enumerate(items) if i[0] == "stop"]
        if stops:
            # A stop goes first, and a start sent before it must not run after it.
            for k in stops:
                self._execute(*items[k])
        for k, (cmd, request, fut) in enumerate(items):
            if cmd == "stop":
                continue
            if cmd == "start" and stops and k < stops[-1]:
                self._reply(fut, error="a stop was sent after this start")
            else:
                self._execute(cmd, request, fut)

    def _execute(self, cmd, request, fut):
        error = None
        try:
            getattr(self, f"_cmd_{cmd}")(request)
        except (Refused, ValueError) as e:
            error = str(e)
        except Exception as e:
            traceback.print_exc()
            error = f"internal error: {e!r}"
            self.sup.trip(error)
        self.snapshot = self._snapshot()
        self._reply(fut, error)

    def _reply(self, fut, error=None):
        if fut.set_running_or_notify_cancel():
            fut.set_result({"ok": False, "error": error} if error else
                           {"ok": True, "status": self.snapshot})

    def _cmd_start(self, request):
        sup = self.sup
        profile = Profile.parse(request.get("profile"))
        if sup.heating or sup.state in (State.OFF, State.FAULT):
            sup.start(profile.setpoints, profile.belt_hz)    # refuses, with the reason
            return
        old_log = sup.log
        try:
            path = self._new_log_path()
            sup.log = Log(path)
        except OSError as e:
            raise Refused(f"the session log cannot be written: {e}") from None
        user = str(request.get("user") or "")
        record = Record(path, profile, user, request.get("from"),
                        simulated=getattr(sup.bus, "port_name", None) == SIMULATED)
        sup.event(f"start requested{f' by {user}' if user else ''}"
                  f" from {record.data['from']}, session {record.uuid}: profile "
                  f"{json.dumps(profile.as_dict(), ensure_ascii=False)}")
        # The new session's facts from now on, so that the polls during heat-on
        # (and a fault in it) belong to it, not to the last session.
        old = self.profile, self.session, self.record, self._misses_before
        self.profile, self.record = profile, record
        self._misses_before = self._misses()
        self.session = {"log": path.name, "uuid": record.uuid, "user": user,
                        "from": record.data["from"], "started": None, "ready": None,
                        "ended": None, "end_reason": None, "end_text": None,
                        "misses": 0, "changes": []}
        try:
            sup.start(profile.setpoints, profile.belt_hz)
        except Refused as e:
            sup.event(f"start refused: {e}")
            sup.log.close()
            path.unlink(missing_ok=True)
            sup.log = old_log            # a refused restart goes on in the old log
            self.profile, self.session, self.record, self._misses_before = old
            raise
        except BaseException:
            self.session_log = path
            record.write()
            raise
        old_log.close()
        self.session_log = path
        with self._lock:
            self._last_beat = time.monotonic()      # someone is there
        self.session["started"] = _now()
        if sup.state is State.FAULT:                # heat-on failed
            self._session_ended("fault", sup.fault)
        else:
            record.heat_on(sup.log.elapsed())
        record.write()

    def _cmd_set(self, request):
        """Safety rule 12."""
        sup = self.sup
        if not sup.heating:
            raise Refused(f"the oven is not heating (state {sup.state.name})")
        if not self.profile.draft:
            raise Refused(f"'{self.profile.name}' is not a draft: only a draft can be "
                          "changed while it runs")
        zones, hz = request.get("zones") or {}, request.get("belt_hz")
        if not isinstance(zones, dict) or not all(
                k.isascii() and k.isdigit() and type(sv) is int for k, sv in zones.items()):
            raise ValueError('zones must be like {"11": 250}, with whole numbers')
        if hz is not None and type(hz) not in (int, float):
            raise ValueError("belt_hz must be a number")
        old = self.profile
        sup.change({int(k): sv for k, sv in zones.items()}, hz)
        if sup.state is State.FAULT:
            raise Refused(f"the session was stopped: {sup.fault}")
        self.profile = dataclasses.replace(
            old, setpoints=dict(sup.setpoints), belt_hz=sup.belt,
            version=str(request.get("version") or old.version))
        user = str(request.get("user") or "")
        # a new dict: snapshots already given out must not change
        self.session = self.session | {"changes": self.session["changes"] + [{
            "time": _now(), "user": user, "version": self.profile.version,
            "setpoints": self.profile.as_dict()["setpoints"], "belt_hz": sup.belt}]}
        if self.record:
            self.record.change(sup.log.elapsed(), user, self.profile.version,
                               self.profile.as_dict()["setpoints"], sup.belt)
            self.record.write()
        sup.event("settings now" + (f" (by {user})" if user else "") + ": "
                  + json.dumps(self.profile.as_dict(), ensure_ascii=False))

    def _cmd_stop(self, request):
        user = str(request.get("user") or "")
        self._finish("stopped", "stop" + (f" by {user}" if user else ""))

    def _cmd_reset(self, request):
        if self.sup.state is not State.FAULT:
            raise Refused("there is no fault")
        self.sup.reset()

    def _cmd_belt(self, request):
        hz = request.get("hz")
        if type(hz) not in (int, float):
            raise ValueError("hz must be a number (0 = stop)")
        self.sup.run_belt(hz)

    def _finish(self, reason, text):
        # The session is marked ended first: the state change inside stop() publishes a
        # status, and it must not show a stopped session without its end reason.
        if self.sup.heating:
            self._session_ended(reason, text)
        self.sup.stop(text)

    # ------------------------------------------------------ events and logs

    def _session_ended(self, reason, text):
        if self.session and not self.session["ended"]:
            self._count_misses()
            self.session |= {"ended": _now(), "end_reason": reason, "end_text": text}
            if self.record:
                self.record.ended(self.sup.log.elapsed(), reason, text, self.session["misses"])
                self.record.write()

    def _misses(self):
        return sum(st["missed"] for st in self.sup.stats.values())

    def _count_misses(self):
        if self.session and not self.session["ended"]:
            self.session["misses"] = self._misses() - self._misses_before

    def _on_state(self, old, new, why):
        if new is State.READY and self.session and not self.session["ready"]:
            self.session["ready"] = _now()
            if self.record:
                self.record.ready(self.sup.log.elapsed())
                self.record.write()
        elif new is State.FAULT:
            self._session_ended("fault", why)
        self.snapshot = self._snapshot()
        self.publish({"event": "state", "old": old.name, "new": new.name, "why": why,
                      "fault": self.sup.fault})

    def _out(self, text):
        try:
            self.print(text)
        except OSError:
            pass                                # stdout has gone; keep controlling
        self.publish({"event": "log", "time": _now(), "text": str(text)})

    def _new_log_path(self):
        self.log_dir.mkdir(parents=True, exist_ok=True)
        base = self.log_dir / f"session-{datetime.now():%Y%m%d-%H%M%S}"
        path, n = base.with_suffix(".csv"), 1
        while path.exists():
            n += 1
            path = Path(f"{base}-{n}.csv")
        return path

    def _end_log(self):
        if self.session_log:
            self.sup.log.close()
            self.sup.log, self.session_log = Log(None), None
            if self.record:
                self.record.close()
                self.record.write()

    def _snapshot(self):
        """Everything a client can show. A new dict each time, never changed."""
        sup = self.sup
        last = sup.last
        self._count_misses()

        def temps(r):
            return {"pv": r.pv, "out": r.out} if r else None
        zones = {}
        for z in sup.zones:
            r = last.get(z.name)
            zones[z.name] = temps(r) | {"sv": r.sv} if r else None
            if r and sup.heating:
                # trips_at_next: after a lowered SV, the limit once the PV is down
                now_, next_ = sup.trip_limit(z.zone)
                zones[z.name] |= {"trips_at": now_, "trips_at_next": next_}
                # in_band: within the READY rule's band of the session SV (issue #10)
                sv = sup.setpoints.get(z.zone)
                if sv is not None:
                    zones[z.name]["in_band"] = abs(r.pv - sv) <= sup.limits.ready_band
        sensors = {}
        for s in sup.sensors:
            r = last.get(s.name)
            sensors[s.name] = temps(r) | {"open": r.open} if r else None
        v = last.get(sup.vfd.name)
        with self._lock:
            now = time.monotonic()
            clients = sum(now - t < CLIENT_SEEN_S for t in self._clients.values())
            for c in [c for c, t in self._clients.items() if now - t >= CLIENT_SEEN_S]:
                del self._clients[c]
            beat_age = now - self._last_beat
        return {
            "time": _now(),
            "state": sup.state.name,
            "fault": sup.fault,
            "heating": sup.heating,
            "zones": zones,
            "sensors": sensors,
            "belt": {"wanted_hz": sup.belt, "state": v["state"], "command_hz": v["Fcmd"],
                     "output_hz": v["Fout"], "error": v["error"]} if v else None,
            "profile": self.profile.as_dict() if self.profile else None,
            "session": dict(self.session) if self.session else None,
            "logging": self.session_log is not None and sup.log.w is not None,
            "no_heat_off_ack": [z.name for z in sup.pending_off],
            "port_error": sup.bus.port_error,
            "clients": clients,
            "stops_in_s": round(max(0, self.ui_timeout - beat_age)) if sup.heating else None,
        }


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


class SocketServer:
    """Serves one Service on a Unix socket, in a thread of its own."""

    COMMANDS = ("start", "set", "stop", "reset", "belt")       # for the control loop

    def __init__(self, service, path):
        self.service = service
        self.path = Path(path)
        self.subscribers = set()
        self._sock = self._bind()
        self._loop = asyncio.new_event_loop()
        self._closing = asyncio.Event()
        self._thread = threading.Thread(target=self._run, name="socket", daemon=True)
        service.publish = self.publish
        service.alive = self._thread.is_alive
        ready = threading.Event()
        self._loop.call_soon(ready.set)         # runs once the loop does
        self._thread.start()
        if not ready.wait(5):
            raise OSError("the socket server did not start")

    def _bind(self):
        if self.path.exists():
            if not stat.S_ISSOCK(self.path.stat().st_mode):
                raise OSError(f"{self.path} exists and is not a socket")
            with socket.socket(socket.AF_UNIX) as s:
                try:
                    s.connect(str(self.path))
                except OSError:
                    self.path.unlink()          # left by a service that was killed
                else:
                    raise OSError(f"opentorchd is already running on {self.path}")
        self.path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
        s = socket.socket(socket.AF_UNIX)
        s.setblocking(False)
        old = os.umask(0o117)                   # owner and group only
        try:
            s.bind(str(self.path))
        finally:
            os.umask(old)
        s.listen(100)                           # clients can connect from here on
        return s

    def close(self):
        if self._thread.is_alive():
            # run_forever() may not have begun yet; the event covers both
            self._loop.call_soon_threadsafe(self._closing.set)
            self._thread.join(5)
        self.path.unlink(missing_ok=True)

    def publish(self, event):
        """Called from the control loop."""
        if self._thread.is_alive():
            line = _line(event)
            try:
                self._loop.call_soon_threadsafe(self._broadcast, line)
            except RuntimeError:
                pass                            # the loop is closing

    def _run(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        finally:
            tasks = asyncio.all_tasks(self._loop)
            for t in tasks:
                t.cancel()
            self._loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
            self._loop.close()

    async def _serve(self):
        server = await asyncio.start_unix_server(self._client, sock=self._sock,
                                                 limit=MAX_LINE)
        await self._closing.wait()
        server.close()

    def _broadcast(self, line):
        for w in list(self.subscribers):
            if w.transport.get_write_buffer_size() > MAX_BACKLOG:
                self.subscribers.discard(w)
                w.transport.abort()             # it does not read: let it go
            else:
                w.write(line)

    async def _client(self, reader, writer):
        try:
            while True:
                try:
                    line = await reader.readline()
                except ValueError:              # longer than MAX_LINE
                    writer.write(_line({"ok": False, "error": "request too long"}))
                    await writer.drain()
                    return
                if not line:
                    return
                writer.write(_line(await self._answer(line, writer)))
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            self.subscribers.discard(writer)
            writer.close()

    async def _answer(self, line, writer):
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError
        except ValueError:
            return {"ok": False, "error": "a request is one JSON object per line"}
        cmd = request.get("cmd")
        service = self.service
        if cmd in self.COMMANDS:
            if service.quit:
                reply = {"ok": False, "error": "opentorchd is stopping"}
            else:
                # shielded: a client that goes away does not cancel its command
                reply = await asyncio.shield(
                    asyncio.wrap_future(service.submit(cmd, request)))
        elif cmd == "status":
            reply = {"ok": True, "status": service.snapshot}
        elif cmd == "config":
            reply = {"ok": True, "config": service.config()}
        elif cmd == "history":
            reply = {"ok": True, "history": service.history.get()}
        elif cmd == "subscribe":
            self.subscribers.add(writer)
            reply = {"ok": True, "status": service.snapshot}
        elif cmd == "heartbeat":
            client = request.get("client")
            if isinstance(client, str) and client:
                service.heartbeat(client)
                reply = {"ok": True}
            else:
                reply = {"ok": False, "error": "client must be a name"}
        else:
            reply = {"ok": False, "error": f"unknown command {cmd!r}"}
        return reply | {"id": request["id"]} if "id" in request else reply


def _line(obj):
    return json.dumps(obj, ensure_ascii=False).encode() + b"\n"
