"""CSV log of a session on the oven: one row per reading and per event.

Event rows (start, heat on and off, state changes, faults) are synced to the
disk at once (fsync), so that a power cut keeps them. Reading rows are left to
the kernel's writeback; on the Pi deploy/sysctl/ shortens that to about 5 s.
Without this, a power cut 20 s into a session left the log empty (0 bytes),
2026-12-22.
"""

import csv
import os
import sys
import time
from datetime import datetime

from . import protocol as pr


class Log:
    def __init__(self, path):
        self.f = open(path, "w", newline="") if path else None
        self.w = csv.writer(self.f) if path else None
        if self.w:
            self.w.writerow(["time", "elapsed_s", "state", "device", "pv", "out", "sv", "note"])
        self.t0 = time.monotonic()

    def elapsed(self):
        """Seconds since the log started: the elapsed_s of a row written now."""
        return time.monotonic() - self.t0

    def row(self, state, device, vals, note="", sync=False):
        if self.w:
            vals = tuple(vals or ())[:3]
            try:
                self.w.writerow([datetime.now().strftime("%H:%M:%S.%f")[:-3],
                                 f"{time.monotonic() - self.t0:.1f}", state, device,
                                 *vals, *[""] * (3 - len(vals)), note])
                self.f.flush()
                if sync:
                    os.fsync(self.f.fileno())
            except OSError as e:
                # a full disk must not stop the control loop
                self.w = None
                print(f"SESSION LOG STOPPED: {e}", file=sys.stderr)

    def event(self, text, out=print):
        out(f"{datetime.now():%H:%M:%S}  ** {text}")
        self.row("event", "", None, text, sync=True)

    def readings(self, state, zones):
        """zones: {addr: (pv, out, sv) or None}"""
        for addr, r in zones.items():
            self.row(state, pr.device_name(addr), r, "" if r else "no reply")

    def close(self):
        if self.f:
            try:
                self.f.close()
            except OSError:
                pass
