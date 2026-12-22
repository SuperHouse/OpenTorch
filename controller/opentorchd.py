#!/usr/bin/env python3
"""opentorchd: the oven controller service.

  opentorchd.py --port /dev/cu.usbserial-XXXX     the oven
  opentorchd.py --fake                            the simulated oven

It owns the serial port, applies the safety rules (oven/supervisor.py), writes
a CSV log of every session, and serves the clients (ovenctl, the UI) on a Unix
socket (oven/server.py). Ctrl-C or SIGTERM sends heat-off and ends it.

When it starts, or finds the oven powered up, it sends heat-off to every zone:
the cards keep heating at their last command if the service dies.

Configuration file (--config, TOML), every key optional:
  port = "/dev/..."           socket = "/run/opentorch/supervisor.sock"
  log_dir = "..."             ui_timeout_s = 300   (safety rule 11)
  [limits]                    any field of Limits in oven/supervisor.py
"""

import argparse
import dataclasses
import signal
import sys
import tomllib
from pathlib import Path

from oven import protocol as pr
from oven.bus import Bus, BusError
from oven.client import default_socket
from oven.server import SIMULATED, Service, SocketServer
from oven.supervisor import Limits, Supervisor

KEYS = {"port": str, "socket": str, "log_dir": str, "ui_timeout_s": (int, float), "limits": dict}


def load_config(path):
    """A wrong key or type is an error: a safety limit must not be ignored
    because of a typing mistake."""
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    for k, v in cfg.items():
        if k not in KEYS:
            raise ValueError(f"{path}: unknown key {k}")
        if not isinstance(v, KEYS[k]) or isinstance(v, bool):
            raise ValueError(f"{path}: wrong type for {k}")
    if not cfg.get("ui_timeout_s", 1) > 0:
        raise ValueError(f"{path}: ui_timeout_s must be above 0")
    known = {f.name for f in dataclasses.fields(Limits)}
    for k, v in cfg.get("limits", {}).items():
        if k not in known:
            raise ValueError(f"{path}: unknown limit {k}")
        if type(v) not in (int, float) or not v > 0:
            raise ValueError(f"{path}: limit {k} must be a number above 0")
        if isinstance(getattr(Limits, k), int) and type(v) is not int:
            raise ValueError(f"{path}: limit {k} must be a whole number")
    return cfg


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    which = ap.add_mutually_exclusive_group()
    which.add_argument("--port", help="serial device")
    which.add_argument("--fake", action="store_true", help="use a simulated oven")
    ap.add_argument("--config", help="TOML configuration file")
    ap.add_argument("--socket", help=f"default {default_socket()}")
    ap.add_argument("--log-dir", help="default: logs/ beside this file")
    ap.add_argument("--ui-timeout", type=float, metavar="S",
                    help="stop a session after this long without a UI (default 300 s)")
    args = ap.parse_args()
    try:
        cfg = load_config(args.config) if args.config else {}
    except (OSError, ValueError) as e:
        sys.exit(f"configuration: {e}")
    port = args.port or cfg.get("port")
    ui_timeout = args.ui_timeout if args.ui_timeout is not None else cfg.get("ui_timeout_s", 300)
    if not ui_timeout > 0:
        ap.error("--ui-timeout must be above 0")
    if args.fake:
        from tests.fake_oven import simulated_oven as factory
        port = SIMULATED
    elif port:
        import serial
        factory = serial.Serial
    else:
        ap.error("give --port or --fake, or port in the configuration file")

    sys.stdout.reconfigure(line_buffering=True)
    # Without the adapter the service still starts (state OFF, the UI shows
    # the port error), and opens the port when the adapter is plugged in.
    bus = Bus(port, read_only=False, serial_factory=factory, missing_ok=True)
    if bus.port_error:
        print(f"opentorchd: no serial port yet ({bus.port_error}); "
              "it is opened when the adapter is plugged in")
    server = None
    try:
        try:
            bus.detect_echo(pr.ZONE_ADDRS[0])
        except (BusError, OSError) as e:
            sys.exit(f"{port}: {e}")
        sup = Supervisor(bus, Limits(**cfg.get("limits", {})), sensors=True, vfd_every=1)
        service = Service(sup, args.log_dir or cfg.get("log_dir") or
                          Path(__file__).parent / "logs", ui_timeout)
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, service.shut_down)
        path = args.socket or cfg.get("socket") or default_socket()
        try:
            server = SocketServer(service, path)
        except OSError as e:
            sys.exit(str(e))
        print(f"opentorchd: {port}, socket {path}")
        service.serve()
    finally:
        if server:
            server.close()
        bus.close()


if __name__ == "__main__":
    main()
