"""Supervisor: heating state machine and safety rules for the R350.

States (replacement-plan.md, "Oven states"):
  OFF      no device answers and the oven is not heating: it has no power
           until the green Start is pressed. One zone card is tried per poll;
           when one answers, every device is read again.
  IDLE     powered, heaters off, belt stopped.
  HEATING  heaters on, zones not yet settled. Do not load boards.
  READY    heaters on, every zone settled at its SV. Load boards.
  COOLING  heaters off after a session, until every zone is below `belt_cool_pv`
           and the belt (if the supervisor runs it) has been stopped.
           start() is allowed, as in IDLE.
  FAULT    a safety rule fired. Latched, also while the oven has no power:
           reset() is needed before the next start().
HEATING -> READY when every zone of the session is within `ready_band` of its SV
for `ready_hold_s`; back to HEATING when a zone is outside `ready_lost_band`
for `ready_lost_s`. The safety rules are the same in both (`heating`).

Safety rules (replacement-plan.md, "Safety requirements"):
  - A stop is final. Heat-on is sent only by start(), once per zone. Polling
    never turns a zone on.
  - Zone 1 is the heater-contactor enable (its AL2 output, active while it
    runs with AL2 = 400). It is turned on first and off first, so a stop or
    fault drops heater mains before anything else. After the heat-offs, its
    AL2 goes back to 0.
  - Comms loss: a zone that fails `comms_fail_polls` polls in a row while
    heating (each poll is `read_tries` reads) is a fault. Single misses
    happen while heating (switching noise), so they are only counted.
  - Over-temperature: a heating zone at the highest SV among itself and its
    physical neighbours (ZONE_NEIGHBOURS) + margin, or any other zone at the
    highest SV + margin, is a fault. Neighbours count because a zone next to
    a hotter one is heated past its own SV (Z9/Z10 at 160 beside Z11/Z12 at
    255/260 in the production SVs); a card that keeps heating is still caught,
    later for such a zone. PV above OPEN_TC_PV (open thermocouple)
    is a fault too. After a stop PVs rise for about a minute (heat stored in
    the plates); that is only logged.
  - Setpoints changed during a session (rule 12, change()): the limits above are
    calculated again. One that goes up does so at once. One that goes down
    follows the PV down: until the PV is RELEASE_BELOW under the new limit,
    the zone trips at the old limit or at its lowest PV since the change +
    margin, whichever is lower. change() never sends heat-on.
  - A heat-off that is not acked is retried every poll until it is.
  - The conveyor runs while the oven is hot (rule 10). start() runs it before
    any heat-on and refuses to heat unless the VFD reports running at the
    commanded frequency with no error. While heating, a stopped belt, a VFD
    error or VFD comms loss is a fault. After a stop or fault the belt keeps
    running until every zone reads below `belt_cool_pv`, then it is stopped.
    Without the belt, start() refuses any SV above `max_sv_no_belt`.

The supervisor is not thread-safe: one caller drives start/stop/step.
"""

import signal
import threading
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum

from . import protocol as pr
from .bus import BusError
from .devices import AL2_HEAT, OPEN_TC_PV, SensorCard, Vfd, ZoneCard
from .sessionlog import Log

ENABLE_SV = 5   # °C, zone 1 SV when it runs only as the heater-contactor enable

RELEASE_BELOW = 5   # °C, see rule 12 above: PV noise at the new limit must not trip

# Zones whose heat reaches each zone: the same column (top/bottom) and the
# columns either side. Layout (CLAUDE.md, "Heater layout"), entry -> exit:
#   top     Z1  Z3  Z5  Z7  [------ Z9 ------]
#   bottom  Z2  Z4  Z6  Z8  Z10   Z11   Z12
ZONE_NEIGHBOURS = {
    1: (2, 3, 4),
    2: (1, 3, 4),
    3: (1, 2, 4, 5, 6),
    4: (1, 2, 3, 5, 6),
    5: (3, 4, 6, 7, 8),
    6: (3, 4, 5, 7, 8),
    7: (5, 6, 8, 9, 10),
    8: (5, 6, 7, 9, 10),
    9: (7, 8, 10, 11, 12),
    10: (7, 8, 9, 11),
    11: (9, 10, 12),
    12: (9, 11),
}


class State(Enum):
    OFF = "off"
    IDLE = "idle"
    HEATING = "heating"
    READY = "ready"
    COOLING = "cooling"
    FAULT = "FAULT"


class Refused(Exception):
    """start() or reset() was refused; nothing was turned on."""


@dataclass
class Limits:
    max_sv: int = 280            # °C, highest SV start() accepts
    overtemp_margin: int = 20    # °C above SV
    comms_fail_polls: int = 3    # failed polls in a row of one zone -> fault
    read_tries: int = 2          # reads per poll before the poll counts as failed
    max_belt_hz: float = 15.0    # highest conveyor frequency start() accepts
    max_sv_no_belt: int = 100    # °C, highest SV start() accepts without the conveyor
    belt_cool_pv: int = 80       # °C, after heat-off the belt stops once every zone is below
    ready_band: int = 10         # °C from SV, every zone, to become READY ...
    ready_hold_s: float = 180    # ... for this long without a break
    ready_lost_band: int = 15    # °C from SV, any zone, to lose READY ...
    ready_lost_s: float = 60     # ... for this long without a break


@contextmanager
def _no_interrupt():
    """Ignore Ctrl-C while heat-offs are sent, so a second press cannot cut
    the sequence short (main thread only; signals cannot be set elsewhere)."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    old = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, old)


class Supervisor:
    def __init__(self, bus, limits=None, log=None, out=print, sensors=False, vfd_every=0,
                 clock=time.monotonic):
        """sensors: also poll T1-T4. vfd_every: read the VFD status every N
        polls (0 = never) while the supervisor is not running the belt.
        Neither can raise a fault. While it runs the belt, the VFD is read
        every poll."""
        self.bus = bus
        self.limits = limits or Limits()
        self.log = log or Log(None)
        self.out = out
        self.zones = [ZoneCard(bus, n) for n in range(1, len(pr.ZONE_ADDRS) + 1)]
        self.z1 = self.zones[0]
        self.sensors = [SensorCard(bus, n) for n in range(1, 5)] if sensors else []
        self.vfd = Vfd(bus)
        self.vfd_every = vfd_every
        self.belt = None             # Hz while the supervisor runs the belt, else None
        self.state = State.IDLE
        self.fault = None
        self.setpoints = {}          # zone number -> SV of the current/last session
        self.pending_off = []        # ZoneCards whose heat-off was not acked
        self.last = {}               # device name -> last reading or None
        self.stats = {}              # device name -> Counter (see _poll)
        self.polls = 0
        self.bus_silent = False      # no device answered the last poll
        self.on_state = None         # called as on_state(old, new, why)
        self.clock = clock
        self._settled_since = None   # when every zone came within ready_band
        self._outside_since = {}     # zone number -> when it left ready_lost_band
        self._belt_unsure = False    # the bus went silent while the belt ran
        self._warned = set()
        self._held = {}              # zone number -> limit that still follows its PV down

    @property
    def heating(self):
        """Heat is commanded on (HEATING or READY)."""
        return self.state in (State.HEATING, State.READY)

    def _set_state(self, new, why=""):
        if new is self.state:
            return
        old, self.state = self.state, new
        self.event(f"STATE {old.name} -> {new.name}" + (f": {why}" if why else ""))
        if self.on_state:
            self.on_state(old, new, why)

    def _cooled(self, zones):
        """Every zone answered and reads below belt_cool_pv. An open
        thermocouple reads ~1360, so it counts as hot."""
        return bool(zones) and all(r is not None and r.pv < self.limits.belt_cool_pv
                                   for r in zones.values())

    def _heat_is_off(self, why):
        """The state after a stop or a fault reset: COOLING, or IDLE if there
        is nothing left to cool."""
        cooled = self.belt is None and self._cooled(
            {z.zone: self.last.get(z.name) for z in self.zones})
        self._set_state(State.IDLE if cooled else State.COOLING, why)

    # ------------------------------------------------------------ commands

    def start(self, setpoints, belt_hz=None):
        """setpoints: {zone number: SV}. Zone 1 always runs (it holds the
        heater contactor in); if it is not in setpoints it gets SV ENABLE_SV
        so it does not heat. belt_hz: run the conveyor at this frequency
        (None = leave it alone; only allowed up to max_sv_no_belt). Allowed
        in IDLE and COOLING."""
        try:
            self._start(setpoints, belt_hz)
        except Refused:
            # the belt may be running now, and is stopped once the oven is cool
            if self.state is State.IDLE and self.belt is not None:
                self._set_state(State.COOLING, "start refused, the belt is not stopped yet")
            raise

    def _start(self, setpoints, belt_hz):
        if self.state is State.OFF:
            if self.bus.port_error:
                raise Refused(f"no serial port ({self.bus.port_error})")
            raise Refused("the oven is off: press the green Start on the oven")
        if self.state not in (State.IDLE, State.COOLING):
            raise Refused(f"state is {self.state.value}"
                          + (f" ({self.fault}); reset first" if self.fault else ""))
        if not setpoints:
            raise Refused("no zones given")
        for zone, sv in setpoints.items():
            if not 1 <= zone <= len(self.zones):
                raise Refused(f"no zone {zone}")
            if not 0 < sv <= self.limits.max_sv:
                raise Refused(f"zone {zone} SV {sv} is outside 1-{self.limits.max_sv} °C")
        if belt_hz is None:
            if max(setpoints.values()) > self.limits.max_sv_no_belt:
                raise Refused(f"SV above {self.limits.max_sv_no_belt} °C needs the "
                              "conveyor running")
        elif not 0 < belt_hz <= self.limits.max_belt_hz:
            raise Refused(f"conveyor {belt_hz} Hz is outside 0-{self.limits.max_belt_hz} Hz")

        before = {}
        for z in self.zones:
            try:
                before[z.zone] = z.read_status(tries=self.limits.read_tries)
            except BusError:
                raise Refused(f"{z.name} does not answer (oven not started?)") from None
        # the limits that apply once it heats: a zone still hot from a hotter
        # session must not start a session that trips on the first poll
        hot = self._over_limit(before, setpoints, heating=True)
        if hot:
            raise Refused("; ".join(hot))
        enable_only = 1 not in setpoints
        if enable_only and before[1].pv < ENABLE_SV + 3:
            raise Refused(f"Z1 reads {before[1].pv} °C; it must read above {ENABLE_SV + 3} °C "
                          "to act as the enable without heating")

        self.setpoints = dict(setpoints)
        self._all_off("before start")
        if self.pending_off:
            raise Refused("no ack to heat-off from "
                          + ", ".join(z.name for z in self.pending_off))
        if belt_hz is not None:
            self._start_belt(belt_hz, before)
        try:
            for zone, sv in sorted(setpoints.items()):
                self.zones[zone - 1].set_sv(sv)
            if enable_only:
                self.z1.set_sv(ENABLE_SV)
            self.z1.set_al2(AL2_HEAT)
        except BusError as e:
            raise Refused(f"setting up the cards failed: {e}") from None
        self.event("SV written and read back: " + ", ".join(
            f"Z{n} {before[n].sv}->{sv}" for n, sv in sorted(setpoints.items()))
            + (f"; Z1 {before[1].sv}->{ENABLE_SV} (enable only)" if enable_only else "")
            + f"; Z1 AL2 = {AL2_HEAT}")

        self._set_state(State.HEATING, "start")
        self._warned.clear()
        self._held.clear()
        self._settled_since = None
        self._outside_since.clear()
        for st in self.stats.values():
            st["fail_run"] = 0       # misses from before the session do not count
        try:
            self.z1.heat_on()
            for zone in sorted(setpoints):
                if zone != 1:
                    self.zones[zone - 1].heat_on()
        except BusError as e:
            self._trip(f"heat-on failed: {e}")
            return
        self.event("HEAT ON: Z1" + (" (enable)" if enable_only else "")
                   + "".join(f", Z{n}" for n in sorted(setpoints) if n != 1))

    def change(self, setpoints=None, belt_hz=None):
        """Change SVs and the belt speed of the session that is going on (safety
        rule 12). setpoints: {zone number: SV}, only the zones to change; they
        must be zones of this session, so nothing is turned on or off. If a card
        or the drive does not take its value, the session is stopped as a fault,
        because the oven would heat at unknown settings."""
        if not self.heating:
            raise Refused(f"the oven is not heating (state {self.state.name})")
        new = {}
        for zone, sv in (setpoints or {}).items():
            if zone not in self.setpoints:
                raise Refused(f"zone {zone} is not heated in this session; "
                              "a change cannot turn it on")
            if sv == 0:
                raise Refused(f"a change cannot turn zone {zone} off")
            if not 0 < sv <= self.limits.max_sv:
                raise Refused(f"zone {zone} SV {sv} is outside 1-{self.limits.max_sv} °C")
            if sv != self.setpoints[zone]:
                new[zone] = sv
        if belt_hz is not None:
            if self.belt is None:
                raise Refused("this session does not use the conveyor")
            if not 0 < belt_hz <= self.limits.max_belt_hz:
                raise Refused(f"conveyor {belt_hz} Hz is outside 0-{self.limits.max_belt_hz} Hz")
            if round(belt_hz * 100) == round(self.belt * 100):
                belt_hz = None
        after = self.setpoints | new
        if self.belt is None and max(after.values()) > self.limits.max_sv_no_belt:
            raise Refused(f"SV above {self.limits.max_sv_no_belt} °C needs the "
                          "conveyor running")
        if not new and belt_hz is None:
            raise Refused("nothing to change")

        text = [f"Z{n} {self.setpoints[n]}->{sv}" for n, sv in sorted(new.items())]
        if belt_hz is not None:
            text.append(f"belt {self.belt:.2f}->{belt_hz:.2f} Hz")
        try:
            for zone, sv in sorted(new.items()):
                self.zones[zone - 1].set_sv(sv)
            if belt_hz is not None:
                self.vfd.set_frequency(belt_hz)
        except BusError as e:
            self._trip(f"changing the settings failed: {e}")
            return
        for n in range(1, len(self.zones) + 1):
            old = self.trip_limit(n)[0]
            lower = self._limit(n, after, True)[0]
            r = self.last.get(f"Z{n}")
            if lower < old and not (r and r.pv < lower - RELEASE_BELOW):
                self._held[n] = old
            else:
                self._held.pop(n, None)
        self.setpoints = after
        if belt_hz is not None:
            self.belt = belt_hz
        self.event("CHANGED: " + ", ".join(text))
        self._settled_since = None
        self._outside_since.clear()
        self._set_state(State.HEATING, "settings changed")

    def stop(self, reason="stop"):
        """Heat-off to every zone, zone 1 first. Safe in any state. A fault
        stays latched."""
        was_heating = self.heating
        self._all_off(reason)
        if was_heating:
            self._heat_is_off(reason)

    def trip(self, reason):
        """Stop a session as a fault, for a cause found outside this class."""
        if self.heating:
            self._trip(reason)

    def take_over(self, why):
        """Make the oven safe when nothing is known about what it was told
        before (the service started, or the oven was powered up): heat-off to
        every zone. A belt that already runs is stopped once the oven is cool."""
        if self.heating:
            return
        self._all_off(why)
        try:
            v = self.vfd.status(tries=self.limits.read_tries)
        except BusError:
            return
        if v["state"] == "running" and self.belt is None:
            self.belt = v["Fcmd"]
            self.event(f"the conveyor was already running at {self.belt:.2f} Hz")
            if self.state is State.IDLE:
                self._set_state(State.COOLING, "the conveyor runs until the oven is cool")

    def run_belt(self, hz):
        """Run (hz) or stop (0) the belt by hand. Only in IDLE: in every other
        state the belt belongs to the safety rules. It is not stopped by the
        supervisor, and start() takes it over."""
        if self.state is not State.IDLE:
            raise Refused(f"the belt can only be changed by hand in IDLE, not {self.state.name}")
        if not 0 <= hz <= self.limits.max_belt_hz:
            raise Refused(f"conveyor {hz} Hz is outside 0-{self.limits.max_belt_hz} Hz")
        try:
            self.vfd.run(hz) if hz else self.vfd.stop()
            self.last[self.vfd.name] = self.vfd.status(tries=self.limits.read_tries)
        except BusError as e:
            raise Refused(f"conveyor: {e}") from None
        self.event(f"CONVEYOR {f'RUN by hand: {hz:.2f} Hz' if hz else 'STOP by hand'}")

    def reset(self):
        if self.state is not State.FAULT:
            return
        if self.pending_off:
            raise Refused("heat-off still not acked by "
                          + ", ".join(z.name for z in self.pending_off))
        why, self.fault = f"fault reset ({self.fault})", None
        self._heat_is_off(why)

    # ------------------------------------------------------------ polling

    def step(self, abort=None):
        """One poll round: read every device, apply the safety rules.
        Returns {device name: reading or None}.
        abort: called between devices while heating; if it returns true the
        round is given up and None is returned (a stop must not wait for the
        rest of the round)."""
        self.polls += 1
        self._retry_pending()
        if self.bus_silent and not self.heating:
            # Reading 16 silent devices takes about 10 s, so try one zone card
            # per poll, in turn (one dead card must not hide the others).
            z = self.zones[self.polls % len(self.zones)]
            if self._poll(z, z.read_status) is None:
                return dict.fromkeys(self.last)
        todo = [(z, z.read_status) for z in self.zones]
        todo += [(s, s.read) for s in self.sensors]
        if self.belt is not None or (
                self.vfd_every and self.polls % self.vfd_every == 1 % self.vfd_every):
            todo.append((self.vfd, self.vfd.status))
        readings = {}
        for dev, read in todo:
            if abort and self.heating and abort():
                return None
            readings[dev.name] = self._poll(dev, read)
        zones = {z.zone: readings[z.name] for z in self.zones}
        self.last.update(readings)
        self.bus_silent = not any(readings.values())
        if self.bus_silent and self.belt is not None:
            self._belt_unsure = True
        elif self._belt_unsure and readings.get(self.vfd.name):
            # Back from silence. If the oven lost power the drive has stopped,
            # and the belt is not started again without an operator.
            self._belt_unsure = False
            if not self.heating and readings[self.vfd.name]["state"] != "running":
                self.belt = None
                self.event("the conveyor stopped while no device answered")

        state = self.state.value
        self.log.readings(state, {z.addr: (r.pv, r.out, r.sv) if r else None
                                  for z, r in zip(self.zones, zones.values())})
        for s in self.sensors:
            r = readings[s.name]
            self.log.row(state, s.name, (r.pv, r.out) if r else None,
                          ("open" if r.open else "") if r else "no reply")
        if self.vfd.name in readings:
            r = readings[self.vfd.name]
            self.log.row(state, self.vfd.name, None, (
                f"{r['state']} status 0x{r['status']:04X} Fcmd {r['Fcmd']:.2f} "
                f"Fout {r['Fout']:.2f} error {r['error']}") if r else "no reply")

        if self.heating:
            watched = self.zones + ([self.vfd] if self.belt is not None else [])
            lost = [d.name for d in watched
                    if self.stats[d.name]["fail_run"] >= self.limits.comms_fail_polls]
            if lost:
                self._trip(f"comms loss: {', '.join(lost)} failed "
                           f"{self.limits.comms_fail_polls} polls in a row")
        if self.heating and self.belt is not None:
            problem = self._belt_problem(readings[self.vfd.name])
            if problem:
                self._trip(f"conveyor: {problem}")
        hot = self._over_limit(zones)
        if hot and self.heating:
            self._trip("over-temperature: " + "; ".join(hot))
        elif hot:
            new = [h for h in hot if h.split()[0] not in self._warned]
            self._warned.update(h.split()[0] for h in hot)
            if new:
                self.event("over limit while not heating (heat already off): "
                           + "; ".join(new))
        if self.heating:
            self._update_ready(zones)
        else:
            if self.belt is not None and not self.bus_silent:
                self._stop_belt_if_cool(zones)
            self._update_not_heating(zones)
        return readings

    def _update_ready(self, zones):
        """HEATING <-> READY. A missed poll is not evidence either way: it
        does not restart a timer, but READY needs every zone to answer."""
        now, lim = self.clock(), self.limits
        error = {n: abs(zones[n].pv - sv) for n, sv in self.setpoints.items() if zones[n]}
        if self.state is State.HEATING:
            if any(e > lim.ready_band for e in error.values()):
                self._settled_since = None
            elif len(error) == len(self.setpoints):
                if self._settled_since is None:
                    self._settled_since = now
                if now - self._settled_since >= lim.ready_hold_s:
                    self._outside_since.clear()
                    self._set_state(State.READY, f"every zone within {lim.ready_band} °C of "
                                                 f"its SV for {lim.ready_hold_s:.0f} s")
            return
        for n, e in error.items():
            if e > lim.ready_lost_band:
                self._outside_since.setdefault(n, now)
            else:
                self._outside_since.pop(n, None)
        lost = [n for n, t in self._outside_since.items() if now - t >= lim.ready_lost_s]
        if lost:
            self._settled_since = None
            self._set_state(State.HEATING, ", ".join(f"Z{n}" for n in sorted(lost))
                            + f" more than {lim.ready_lost_band} °C from SV for "
                              f"{lim.ready_lost_s:.0f} s")

    def _update_not_heating(self, zones):
        if self.state is State.FAULT:
            return
        if self.bus_silent:
            self._set_state(State.OFF, "no device answers")
        elif self.state is State.OFF:
            # with the belt still running it was the bus, not the oven's power
            self._set_state(State.IDLE if self.belt is None else State.COOLING,
                            "the devices answer")
        elif self.state is State.COOLING and self.belt is None and self._cooled(zones):
            self._set_state(State.IDLE, f"every zone below {self.limits.belt_cool_pv} °C")

    def _poll(self, dev, read):
        st = self.stats.setdefault(dev.name, Counter())
        st["polls"] += 1
        for k in range(self.limits.read_tries):
            try:
                r = read()
            except BusError as e:
                st["missed"] += 1
                self.log.row(self.state.value, dev.name, None, f"miss: {e}")
                continue
            st["retried"] += k > 0
            st["fail_run"] = 0
            return r
        st["failed"] += 1
        st["fail_run"] += 1
        st["max_fail_run"] = max(st["max_fail_run"], st["fail_run"])
        return None

    def _limit(self, n, setpoints, heating):
        """The over-temperature limit of zone n -> (°C, what it comes from)."""
        if heating and n in setpoints:
            near = {n: setpoints[n]} | {m: setpoints[m] for m in ZONE_NEIGHBOURS[n]
                                        if m in setpoints}
            hottest = max(near, key=lambda m: (near[m], m == n))
            limit = near[hottest]
            why = "its SV" if hottest == n else f"SV of neighbour Z{hottest}"
        else:
            limit, why = max(setpoints.values()), "highest SV"
        margin = self.limits.overtemp_margin
        return limit + margin, f"{why} + {margin}"

    def trip_limit(self, n):
        """(the PV at which zone n trips now, the lower limit that replaces it
        once the PV is down, or None). Only while heating."""
        limit = self._limit(n, self.setpoints, True)[0]
        held = self._held.get(n)
        return (limit, None) if held is None else (held, limit)

    def _over_limit(self, zones, setpoints=None, heating=None):
        """zones: {zone number: ZoneStatus or None}. Returns the messages."""
        running = setpoints is None and self.heating
        setpoints = self.setpoints if setpoints is None else setpoints
        heating = self.heating if heating is None else heating
        msgs = []
        for n, r in zones.items():
            if r is None:
                continue
            name = f"Z{n}"
            if r.pv > OPEN_TC_PV:
                msgs.append(f"{name} PV {r.pv} (open thermocouple?)")
                continue
            if not setpoints:
                continue
            limit, why = self._limit(n, setpoints, heating)
            if running and n in self._held:
                if r.pv < limit - RELEASE_BELOW:
                    del self._held[n]
                else:
                    limit, why = self._held[n], "limit on the way down after a change"
                    self._held[n] = min(limit, r.pv + self.limits.overtemp_margin)
            if r.pv >= limit:
                msgs.append(f"{name} PV {r.pv} >= {limit} ({why})")
        return msgs

    # ------------------------------------------------------------ conveyor

    def _start_belt(self, hz, zones):
        """Run the belt and check that it runs; Refused if it does not.
        zones: the readings before start, so a refused start on a cold oven
        stops the belt again."""
        self.belt = hz          # from here the belt is ours to stop when cool
        try:
            self.vfd.run(hz)
            s = self.vfd.status(tries=self.limits.read_tries)
        except BusError as e:
            self._stop_belt_if_cool(zones)
            raise Refused(f"conveyor: {e}") from None
        problem = self._belt_problem(s)
        if problem:
            self._stop_belt_if_cool(zones)
            raise Refused(f"conveyor: {problem}")
        self.event(f"CONVEYOR RUN: command {s['Fcmd']:.2f} Hz, output {s['Fout']:.2f} Hz")

    def _belt_problem(self, s):
        """A VFD status reading -> what is wrong with the belt, or None.
        No reading (a missed poll) is left to the comms-loss rule."""
        if s is None:
            return None
        if s["error"]:
            return f"VFD error code {s['error']}"
        if s["state"] != "running":
            return f"VFD {s['state']} (status 0x{s['status']:04X})"
        if abs(s["Fcmd"] - self.belt) > 0.01:
            return f"VFD command {s['Fcmd']:.2f} Hz, not {self.belt:.2f} Hz"
        return None

    def _stop_belt_if_cool(self, zones):
        """Stop the belt once the oven has cooled (see _cooled)."""
        if not self._cooled(zones):
            return
        hottest = max(r.pv for r in zones.values())
        try:
            self.vfd.stop()
        except BusError:
            return              # tried again next poll
        self.belt = None
        self.event(f"CONVEYOR STOP: every zone below {self.limits.belt_cool_pv} °C "
                   f"(hottest {hottest} °C)")
        try:
            self.last[self.vfd.name] = self.vfd.status()    # so that nobody shows it running
        except BusError:
            pass

    # ------------------------------------------------------------ shutdown

    def _trip(self, reason):
        self.fault = reason
        self._set_state(State.FAULT, reason)
        self._all_off("fault")

    def _all_off(self, why):
        # zone 1 first: dropping it drops the heater contactor
        order = [self.z1] + [self.zones[n - 1] for n in sorted(self.setpoints) if n != 1]
        order += [z for z in self.zones if z not in order]
        failed = []
        with _no_interrupt():
            for z in order:
                try:
                    z.heat_off()
                except BusError:
                    failed.append(z)
            try:
                self.z1.set_al2(0)
            except BusError:
                self.event("Z1 AL2 = 0 not confirmed (heat-off was sent)")
        self.pending_off = failed
        if failed:
            self.event(f"HEAT OFF ({why}): NO ACK FROM "
                       + ", ".join(z.name for z in failed)
                       + ". PRESS THE OVEN'S RED STOP. Retrying every poll.")
        else:
            self.event(f"HEAT OFF ({why}): all zones acked, Z1 first")

    def _retry_pending(self):
        if not self.pending_off:
            return
        still = []
        with _no_interrupt():
            for z in self.pending_off:
                try:
                    z.heat_off(tries=1)
                    self.event(f"{z.name} heat-off acked on retry")
                except BusError:
                    still.append(z)
                    continue
                if z is self.z1:
                    try:
                        z.set_al2(0)
                    except BusError:
                        self.event("Z1 AL2 = 0 not confirmed (heat-off was sent)")
        self.pending_off = still

    def event(self, text):
        self.log.event(text, self.out)

    # ------------------------------------------------------------ reports

    def summary(self):
        """Lines describing the missed replies per device."""
        lines = [f"{'dev':<4} {'polls':>6} {'missed':>7} {'retried':>8} {'failed':>7} "
                 f"{'max run':>8}"]
        for name, st in self.stats.items():
            lines.append(f"{name:<4} {st['polls']:>6} {st['missed']:>7} {st['retried']:>8} "
                         f"{st['failed']:>7} {st['max_fail_run']:>8}")
        b = self.bus.stats
        lat = self.bus.latency_ms
        lines.append(f"bus: {b['requests']} requests, {b['ok']} ok, {b['no_reply']} no reply, "
                     f"{b['bad_frame']} bad frames"
                     + (f"; latency {min(lat):.0f}-{max(lat):.0f} ms, "
                        f"mean {sum(lat) / len(lat):.0f} ms" if lat else ""))
        return lines
