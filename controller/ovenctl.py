#!/usr/bin/env python3
"""Command-line control of the R350.

Through the service (opentorchd must run):
  ovenctl.py status                           state, zones, sensors, belt, session
  ovenctl.py heat --profile F | --sv 100 [--zones 1-12] [--minutes 30] [--belt-hz 5]
                                              start, watch, stop when the time is up
  ovenctl.py set [11=250 12=-5 ...] [--belt-hz 5.8]
                                              change the session that `heat` started: a new
                                              SV, or +N / -N from the SV now
  ovenctl.py watch                            show the readings until Ctrl-C
  ovenctl.py stop                             heat off (also: off)
  ovenctl.py reset                            acknowledge a fault
  ovenctl.py belt HZ                          run the belt by hand (0 = stop), IDLE only
An open `heat` or `watch` counts as an open UI (safety rule 11): it keeps a session
going. Ctrl-C in `heat` stops the session; Ctrl-C in `watch` only leaves. If the
terminal closes, the session goes on and the service stops it after 5 minutes,
unless another UI or `watch` is open by then.

Direct mode, where this program opens the serial port itself (opentorchd must
not run; the port is locked):
  ovenctl.py --port P status                  zone PV/OUT/SV, sensors, VFD (read only)
  ovenctl.py --port P off                     heat off to every zone, zone 1 first
  ovenctl.py --port P heat ...                as above; report missed replies
  ovenctl.py --fake ...                       the same against the simulated oven

The rest is about direct mode.

The safety rules are in oven/supervisor.py. Every exit (time up, fault,
Ctrl-C, closing the terminal, an error) sends heat-off to zone 1 first, then
every other zone. The SVs stay on the cards afterwards.

The conveyor runs from before heat-on until every zone is below the cool-down
temperature (--belt-cool); after heat-off the program keeps polling until
then. If it is stopped earlier (Ctrl-C), the belt is left running: the drive
keeps running without comms, and the oven's idle shutdown stops it.

Before running: oven mains on, E-stop released, green Start pressed, vendor PC
disconnected, belt clear. Know where the red Stop / E-stop is.
"""

import argparse
import getpass
import os
import signal
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

from oven import protocol as pr
from oven.bus import Bus, BusError
from oven.client import Client, ServiceError, ServiceLost, default_socket
from oven.profile import Profile
from oven.sessionlog import Log
from oven.supervisor import Limits, Refused, Supervisor

LOG_DIR = Path(__file__).parent / "logs"
PERIOD = 2.0     # s between poll rounds
BELT_HZ = 5.0    # conveyor frequency while hot (tested 2026-11-03)


def parse_zones(text):
    """'all', '1-12', '2,4,6-8' -> sorted zone numbers."""
    if text == "all":
        return list(range(1, len(pr.ZONE_ADDRS) + 1))
    zones = set()
    for part in text.split(","):
        lo, _, hi = part.partition("-")
        zones.update(range(int(lo), int(hi or lo) + 1))
    return sorted(zones)


def load_profile(path):
    """A profile TOML file -> (name, {zone: SV}, belt Hz or None).
    `setpoints` lists all 12 zones in order; 0 leaves a zone off. The SV
    limits are checked by Supervisor.start()."""
    with open(path, "rb") as f:
        data = tomllib.load(f)
    try:
        p = Profile.parse(data, default_name=Path(path).stem)
    except ValueError as e:
        raise ValueError(f"{path}: {e}") from None
    return p.name, p.setpoints, p.belt_hz


def print_header(sup, out=print):
    names = [z.name for z in sup.zones] + [s.name for s in sup.sensors]
    out("time      t(s)  state    " + " ".join(f"{n:>5}" for n in names) + "   belt")


def print_row(sup, readings, t0, out=print):
    names = [z.name for z in sup.zones] + [s.name for s in sup.sensors]
    cells = []
    for n in names:
        r = readings.get(n)
        cells.append("--" if r is None else "open" if getattr(r, "open", False) else r.pv)
    v = readings.get(sup.vfd.name, "")
    belt = "--" if v is None else f"{v['Fout']:.2f}" if v else ""
    out(f"{datetime.now():%H:%M:%S} {time.monotonic() - t0:5.0f}  {sup.state.value:<7}  "
        + " ".join(f"{c:>5}" for c in cells) + f"  {belt:>5}")


def run(sup, seconds, until=None, period=PERIOD, out=print):
    """Poll every `period` s for `seconds`, or until `until(sup)` is true."""
    t0 = sup.log.t0
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        t = time.monotonic()
        print_row(sup, sup.step(), t0, out)
        if until and until(sup):
            return
        time.sleep(max(0.0, period - (time.monotonic() - t)))


def heat(sup, setpoints, seconds, after, period=PERIOD, out=print, belt_hz=None):
    """Start, hold for `seconds`, stop, then watch for at least `after`
    seconds and until the belt has been stopped after cool-down.
    Returns the fault, or None."""
    print_header(sup, out)
    sup.step()
    try:
        sup.start(setpoints, belt_hz)
        if sup.heating:
            run(sup, seconds, lambda s: not s.heating, period, out)
    finally:
        sup.stop("end of session" if sup.heating else "exit")
        if sup.belt is not None and sys.exc_info()[0] is not None:
            belt_left_running(sup)
    if after > 0 or sup.belt is not None:
        end = time.monotonic() + after
        silent = []
        full = []        # zone readings of the last poll that every zone answered

        def stop_watch(s):
            silent.append(s.bus_silent)
            zones = [s.last.get(z.name) for z in s.zones]
            if all(zones):
                full[:] = zones
            if len(silent) >= 3 and all(silent[-3:]):
                return True
            return s.belt is None and time.monotonic() >= end
        try:
            run(sup, float("inf"), stop_watch, period, out)
            if len(silent) >= 3 and all(silent[-3:]):
                sup.event("bus silent: oven no longer started")
                if sup.belt is not None:
                    pvs = [r.pv for r in full]
                    sup.event("cool-down ended by the oven's idle shutdown, which stops "
                              "the belt" + (f" (hottest zone {max(pvs)} °C at the last "
                                            "full poll)" if pvs else ""))
        except KeyboardInterrupt:
            sup.event("after-watch stopped (Ctrl-C); heat was already off")
            if sup.belt is not None:
                belt_left_running(sup)
    return sup.fault


def belt_left_running(sup):
    sup.event("CONVEYOR LEFT RUNNING (cool-down not finished). It stops at the oven's "
              "idle shutdown, or stop it with: phase1.py --port P vfd stop")


def status(sup, out=print):
    readings = sup.step()
    out(f"{'dev':<4} {'PV':>5} {'OUT%':>5} {'SV':>5}")
    for z in sup.zones:
        r = readings[z.name]
        out(f"{z.name:<4} " + (f"{r.pv:>5} {r.out:>5} {r.sv:>5}" if r else "   -- no reply"))
    for s in sup.sensors:
        r = readings[s.name]
        out(f"{s.name:<4} " + (f"{r.pv:>5} {r.out:>5}" + ("  open thermocouple" if r.open else "")
                               if r else "   -- no reply"))
    try:
        al2 = sup.z1.read(pr.AL2)
        out(f"Z1 AL2 = {al2} ({'heater contactor enabled' if al2 else 'off'})")
    except BusError:
        out("Z1 AL2: no reply")
    v = readings.get("VFD")
    out(f"VFD: {v['state']} (status 0x{v['status']:04X}), command {v['Fcmd']:.2f} Hz, "
        f"output {v['Fout']:.2f} Hz, DC bus {v['DCbus']} V, error {v['error']}"
        if v else "VFD: no reply")


# ------------------------------------------------------------ through the service

HEARTBEAT_S = 15     # how often an open `heat` or `watch` reports itself


def show_status(st, out=print):
    out(f"State: {st['state']}" + (f" ({st['fault']})" if st["fault"] else ""))
    if st["port_error"]:
        out(f"Serial port: {st['port_error']}")
    if st["no_heat_off_ack"]:
        out(f"NO ACK TO HEAT-OFF FROM {', '.join(st['no_heat_off_ack'])}: "
            "PRESS THE OVEN'S RED STOP")
    out(f"{'dev':<4} {'PV':>5} {'OUT%':>5} {'SV':>5}")
    for name, r in {**st["zones"], **st["sensors"]}.items():
        out(f"{name:<4} " + ("   -- no reply" if r is None else
                             f"{r['pv']:>5} {r['out']:>5} {r.get('sv', ''):>5}"
                             + ("  open thermocouple" if r.get("open") else "")))
    b = st["belt"]
    out(f"Belt: {b['state']}, command {b['command_hz']:.2f} Hz, output {b['output_hz']:.2f} Hz, "
        f"error {b['error']}" if b else "Belt: no reply")
    if st["session"]:
        r = st["session"]
        out(f"{'Session' if r['ended'] is None else 'Last session'}: '{st['profile']['name']}', "
            + (f"started {r['started']}" if r["started"] else "heat-on in progress")
            + (f" by {r['user']}" if r["user"] else "")
            + (f", ended {r['ended']} ({r['end_text']})" if r["ended"] else "")
            + f", {r['misses']} missed replies, log {r['log']}")
    out(f"Open UIs: {st['clients']}" + (
        f"; the session stops in {st['stops_in_s']} s if none reports" if st["heating"] else ""))


def event_lines(event, t0):
    """What to print for one event of the service."""
    if event["event"] == "log":
        return [event["text"]]              # it starts with its time
    if event["event"] != "poll":
        return []                           # a state change is in the log too
    st = event["status"]
    cells = ["--" if r is None else "open" if r.get("open") else r["pv"]
             for r in {**st["zones"], **st["sensors"]}.values()]
    b = st["belt"]
    return [f"{datetime.now():%H:%M:%S} {time.monotonic() - t0:5.0f}  "
            f"{st['state'].replace('FAULT', 'fault').lower():<7}  "
            + " ".join(f"{c:>5}" for c in cells)
            + f"  {'--' if b is None else format(b['output_hz'], '.2f'):>5}"]


def follow(path, on_status, out=print):
    """Print the service's events and send heartbeats until on_status(status)
    returns true (called with every status)."""
    name = f"ovenctl-{os.getpid()}"
    with Client(path, timeout=30) as events, Client(path) as control:
        st = events.subscribe()
        out("time      t(s)  state    " + " ".join(
            f"{n:>5}" for n in [*st["zones"], *st["sensors"]]) + "   belt")
        t0, beat = time.monotonic(), float("-inf")
        for event in events.events():
            if time.monotonic() - beat >= HEARTBEAT_S:
                control.request("heartbeat", client=name)
                beat = time.monotonic()
            for line in event_lines(event, t0):
                out(line)
            if event["event"] == "poll" and on_status(event["status"]):
                return


def service_heat(path, profile, seconds, user, out=print):
    """Start a session, stop it after `seconds`, watch the cool-down. Returns the
    fault, or None."""
    with Client(path) as control:
        started = control.request("start", profile=profile, user=user, **{"from": "CLI"})["status"]
        log = started["session"]["log"]
        out(f"Started, log {log}")
        end = time.monotonic() + seconds
        last = [started]
        stopped = []

        def on_status(st):
            last[0] = st
            if not st["session"] or st["session"]["log"] != log:
                return True                 # somebody started another session
            if st["heating"] and time.monotonic() >= end and not stopped:
                stopped.append(1)
                control.request("stop", user=f"{user} (time is up)")
            return st["state"] in ("FAULT", "IDLE", "OFF")
        try:
            follow(path, on_status, out)
        except KeyboardInterrupt:
            st = control.status()
            if st["heating"] and st["session"]["log"] == log:
                control.request("stop", user=f"{user} (Ctrl-C)")
                out("\nheat is off; opentorchd cools the oven down")
            else:
                out("\nleft; opentorchd finishes the cool-down")
            return None
        return last[0]["fault"]


def parse_changes(items, setpoints):
    """['11=250', '12=-5'] and the 12 SVs now -> {'11': 250, '12': 255}."""
    zones = {}
    for item in items:
        zone, eq, value = item.partition("=")
        try:
            n, sv = int(zone.lstrip("Zz")), int(value)
            if not eq or not 1 <= n <= len(setpoints) or str(n) in zones:
                raise ValueError
        except ValueError:
            raise ValueError(f"'{item}' must be like 11=250, 11=+5 or 11=-5, "
                             "each zone once") from None
        zones[str(n)] = setpoints[n - 1] + sv if value.strip()[0] in "+-" else sv
    return zones


def service_main(args):
    path = args.socket or default_socket()
    user = getpass.getuser()
    try:
        if args.cmd == "heat":
            name, setpoints, belt_hz, what = heat_request(args)
            if not confirm(what, args.yes):
                return
            profile = Profile(name, setpoints, belt_hz, "cli", draft=True).as_dict()
            fault = service_heat(path, profile, args.minutes * 60, user)
            if fault:
                sys.exit(f"FAULT: {fault}\nAcknowledge it with: ovenctl.py reset")
        elif args.cmd == "watch":
            try:
                follow(path, lambda st: False)
            except KeyboardInterrupt:
                print()
        else:
            with Client(path) as c:
                if args.cmd in ("stop", "off"):
                    st = c.request("stop", user=user)["status"]
                    print(f"Heat off. State: {st['state']}")
                    if st["no_heat_off_ack"]:
                        sys.exit(f"NO ACK FROM {', '.join(st['no_heat_off_ack'])}: "
                                 "PRESS THE OVEN'S RED STOP")
                elif args.cmd == "set":
                    profile = c.status()["profile"]
                    if not profile:
                        raise ValueError("the oven is not heating")
                    zones = parse_changes(args.changes, profile["setpoints"])
                    st = c.request("set", zones=zones, belt_hz=args.belt_hz,
                                   user=user)["status"]
                    p = st["profile"]
                    print("Now: " + ", ".join(f"Z{n} {sv}" for n, sv in
                                              enumerate(p["setpoints"], 1) if sv)
                          + (f" °C, belt {p['belt_hz']} Hz" if p["belt_hz"] else " °C"))
                    for name, r in st["zones"].items():
                        if r and r.get("trips_at_next"):
                            print(f"  {name} PV {r['pv']}: trips at {r['trips_at']} while it "
                                  f"cools, then at {r['trips_at_next']}")
                elif args.cmd == "reset":
                    print("State: " + c.request("reset", user=user)["status"]["state"])
                elif args.cmd == "belt":
                    c.request("belt", hz=args.hz, user=user)
                    print(f"Belt {f'runs at {args.hz} Hz' if args.hz else 'stopped'}")
                else:
                    show_status(c.status())
    except (ServiceError, ValueError) as e:
        sys.exit(f"Refused: {e}")
    except ServiceLost as e:
        sys.exit(f"{e}\n" + (
            "If a session was going, the service stops it by itself when no UI is open."
            if args.cmd in ("heat", "watch") else
            "Start opentorchd, or use --port P for direct mode."))


def heat_request(args):
    """The `heat` arguments -> (name, setpoints, belt Hz or None, question)."""
    if args.profile:
        name, setpoints, profile_hz = load_profile(args.profile)
        what = f"Run profile '{name}': " + ", ".join(
            f"Z{z} {sv}" for z, sv in setpoints.items()) + " °C,"
    else:
        setpoints = {z: args.sv for z in parse_zones(args.zones)}
        name, profile_hz = f"zones {args.zones} at {args.sv} °C", None
        what = f"Heat zone(s) {args.zones} to {args.sv} °C"
    belt_hz = None if args.no_belt else args.belt_hz or profile_hz or BELT_HZ
    belt = ("Conveyor: NOT RUN." if belt_hz is None else
            f"Conveyor runs at {belt_hz} Hz from before heat-on until every "
            f"zone has cooled (about {args.belt_cool or Limits.belt_cool_pv} °C): the belt "
            "must be clear.")
    return name, setpoints, belt_hz, (
        f"{what} and hold for {args.minutes} min"
        + ("" if 1 in setpoints else " (zone 1 runs as the enable only)") + f".\n{belt}")


def confirm(text, assume_yes):
    if assume_yes:
        return True
    return input(f"{text}\nType 'yes' to go ahead: ").strip().lower() == "yes"


def _raise_interrupt(signum, frame):
    raise KeyboardInterrupt(f"signal {signum}")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--socket", help=f"opentorchd's socket (default {default_socket()})")
    ap.add_argument("--port", help="direct mode: serial device, e.g. /dev/cu.usbserial-XXXX")
    ap.add_argument("--fake", action="store_true", help="direct mode with a simulated oven")
    ap.add_argument("--timeout", type=float, default=0.3, help="reply timeout, s")
    ap.add_argument("--gap", type=float, default=0.05, help="idle time between transactions, s")
    ap.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("off", aliases=["stop"])
    sub.add_parser("watch")
    sub.add_parser("reset")
    p = sub.add_parser("set")
    p.add_argument("changes", nargs="*", metavar="ZONE=SV", help="e.g. 11=250 12=-5")
    p.add_argument("--belt-hz", type=float, help="new conveyor frequency")
    p = sub.add_parser("belt")
    p.add_argument("hz", type=float, help="conveyor frequency, 0 = stop")
    p = sub.add_parser("heat")
    which = p.add_mutually_exclusive_group(required=True)
    which.add_argument("--sv", type=int,
                       help=f"setpoint for every zone in --zones, °C (max {Limits.max_sv})")
    which.add_argument("--profile", help="TOML file with per-zone setpoints and belt speed "
                                         "(see profiles/)")
    p.add_argument("--zones", default="all",
                   help="with --sv: e.g. all, 1-12, 2,4,6 (default all)")
    p.add_argument("--minutes", type=float, default=30, help="hold time (default 30)")
    direct = p.add_argument_group("direct mode only (the service has its own configuration)")
    direct.add_argument("--after", type=float,
                   help="seconds to watch after heat off, at least (default 120)")
    p.add_argument("--belt-hz", type=float,
                   help=f"conveyor frequency while hot (default: the profile's, else "
                        f"{BELT_HZ}; max {Limits.max_belt_hz})")
    p.add_argument("--no-belt", action="store_true",
                   help=f"leave the conveyor alone (SV up to {Limits.max_sv_no_belt} °C only)")
    direct.add_argument("--belt-cool", type=int,
                   help="after heat off, stop the belt once every zone is below this, °C "
                        f"(default {Limits.belt_cool_pv})")
    direct.add_argument("--margin", type=int,
                   help=f"over-temperature margin above SV, °C (default {Limits.overtemp_margin})")
    direct.add_argument("--fail-polls", type=int,
                   help="failed polls in a row of one zone that count as comms loss "
                        f"(default {Limits.comms_fail_polls})")
    direct.add_argument("--no-sensors", action="store_true",
                   help="do not poll the profile sensors T1-T4")
    direct.add_argument("--vfd-every", type=int,
                   help="read the VFD status every N polls, 0 = never (default 5)")
    direct.add_argument("--period", type=float, help=f"s between polls (default {PERIOD})")
    direct.add_argument("--log", help="CSV path (default: logs/session-<time>.csv)")
    args = ap.parse_args()
    only_direct = dict(after=120, belt_cool=Limits.belt_cool_pv, margin=Limits.overtemp_margin,
                       fail_polls=Limits.comms_fail_polls, no_sensors=False, vfd_every=5,
                       period=PERIOD, log=None)

    if not (args.fake or args.port):
        if args.cmd == "heat":
            given = [k for k, default in only_direct.items()
                     if getattr(args, k) not in (None, False)]
            if given:
                ap.error("only in direct mode (--port or --fake): "
                         + ", ".join("--" + k.replace("_", "-") for k in given))
        service_main(args)
        return
    if args.socket or args.cmd in ("watch", "reset", "belt", "set"):
        ap.error(f"{'--socket' if args.socket else args.cmd} is for the service, "
                 "not for direct mode (--port or --fake)")
    if args.cmd == "heat":
        for k, default in only_direct.items():
            if getattr(args, k) is None:
                setattr(args, k, default)

    if args.fake:
        from tests.fake_oven import simulated_oven as factory
        port = "fake"
    else:
        import serial
        factory, port = serial.Serial, args.port

    signal.signal(signal.SIGTERM, _raise_interrupt)
    signal.signal(signal.SIGHUP, _raise_interrupt)
    try:
        bus = Bus(port, read_only=False, timeout=args.timeout, gap=args.gap,
                  serial_factory=factory)
    except OSError as e:
        sys.exit(f"{e}\n(in use by opentorchd or another program? Then leave out --port.)")
    log = None
    sup = None
    try:
        if bus.detect_echo(pr.ZONE_ADDRS[0])[0]:
            print("(adapter echo detected and handled)")
        if args.cmd == "status":
            status(Supervisor(bus, sensors=True, vfd_every=1))
        elif args.cmd in ("off", "stop"):
            Supervisor(bus).stop("off command")
        elif args.cmd == "heat":
            _, setpoints, belt_hz, what = heat_request(args)
            if not confirm(what, args.yes):
                return
            LOG_DIR.mkdir(exist_ok=True)
            path = args.log or LOG_DIR / f"session-{datetime.now():%Y%m%d-%H%M}.csv"
            log = Log(path)
            limits = Limits(overtemp_margin=args.margin, comms_fail_polls=args.fail_polls,
                            belt_cool_pv=args.belt_cool)
            sup = Supervisor(bus, limits, log, sensors=not args.no_sensors, vfd_every=args.vfd_every)
            try:
                fault = heat(sup, setpoints, args.minutes * 60, args.after, args.period,
                             belt_hz=belt_hz)
            except KeyboardInterrupt:
                print("\nstopped; heat-off was sent (see above)", file=sys.stderr)
                fault = None
            print("\nMissed replies:")
            for line in sup.summary():
                print("  " + line)
            print(f"\n{'FAULT: ' + fault if fault else 'Done.'}  Log: {path}")
            if fault:
                sys.exit(2)
    except (Refused, ValueError) as e:
        sys.exit(f"Refused: {e}")
    except BusError as e:
        sys.exit(f"Bus error: {e}")
    except KeyboardInterrupt:
        print("\nstopped", file=sys.stderr)
    finally:
        if log:
            log.close()
        bus.close()


if __name__ == "__main__":
    main()
