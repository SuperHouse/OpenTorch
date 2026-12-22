"""The last 30 minutes of readings, in every state, for the UI's chart (issue #7).

The control loop adds one point per poll round; the socket thread reads a copy.
Only in memory: after a restart of opentorchd the chart starts again from
empty. The session logs on the disk are the record.
"""

import threading
import time
from collections import deque

from .devices import OPEN_TC_PV

WINDOW_S = 30 * 60


class History:
    def __init__(self, devices, window_s=WINDOW_S, clock=time.time):
        self.devices = list(devices)
        self.window_s = window_s
        self.clock = clock
        self._rounds = deque()          # (epoch ms, (pv or None per device))
        self._lock = threading.Lock()

    def add(self, readings):
        """readings: {device name: reading or None}, one poll round. A device
        that did not answer, or a probe with an open socket, gets None: the
        chart shows a gap there, not a line across the time without data."""
        now = self.clock()
        row = tuple(self._pv(readings.get(name)) for name in self.devices)
        with self._lock:
            self._rounds.append((int(now * 1000), row))
            cut = (now - self.window_s) * 1000
            while self._rounds and self._rounds[0][0] < cut:
                self._rounds.popleft()

    @staticmethod
    def _pv(r):
        """A zone or probe reading's PV, or None for no reply and for an open
        thermocouple (it reads about 1360 °C, which would spoil the scale)."""
        pv = getattr(r, "pv", None)
        if pv is None or getattr(r, "open", False) or pv > OPEN_TC_PV:
            return None
        return pv

    def get(self):
        """{"window_s", "times": [epoch ms], "series": {name: [pv or None]}}:
        one column per device, in step with times."""
        with self._lock:
            rounds = list(self._rounds)
        return {
            "window_s": self.window_s,
            "times": [t for t, _ in rounds],
            "series": {name: [row[i] for _, row in rounds]
                       for i, name in enumerate(self.devices)},
        }
