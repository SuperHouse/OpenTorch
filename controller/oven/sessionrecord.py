"""The record of a session: a JSON file beside its CSV log (session-<time>.json
beside session-<time>.csv), written by opentorchd. The UI reads it for the
session history and for the upload to Register.

Times are seconds in the log (its elapsed_s column), and one wall-clock time,
at heat-on. The Pi has no clock battery, so its clock can jump when it gets the
time from the network during a session; elapsed time cannot jump.

Fields (FORMAT 1):
  format        1
  uuid          made at the start; Register's session_uuid
  log           the name of the CSV log
  profile       what started: Profile.as_dict()
  user          who started it
  from          "KIOSK", "LAN" or "CLI"
  heat_on       wall clock at heat-on, ISO 8601 with the UTC offset
  heat_on_s     elapsed_s at heat-on
  ready_s       elapsed_s when READY was first reached, or null
  heat_off_s    elapsed_s at heat-off, or null while heating
  end_reason    "stopped", "fault", "no UI" or "service stopped"; null while heating
  end_text      e.g. the fault
  misses        bus misses during the session
  changes       [{at_s, user, version, setpoints, belt_hz}], rule 12 changes
  log_closed    true when the log has ended (after the cool-down)
  simulated     true when opentorchd ran with the simulated oven (--fake): the UI never
                uploads such a session to Register. Missing in records from before
                2026-12-18: false.

A record with log_closed false whose session is not the one opentorchd has now
was cut short: opentorchd was killed, or the computer stopped.
"""

import json
import os
import sys
import uuid
from datetime import datetime

FORMAT = 1
FROM = ("KIOSK", "LAN", "CLI")


class Record:
    def __init__(self, log_path, profile, user, started_from, simulated=False):
        self.path = log_path.with_suffix(".json")
        self.data = {
            "format": FORMAT, "uuid": str(uuid.uuid4()), "log": log_path.name,
            "profile": profile.as_dict(), "user": user,
            "from": started_from if started_from in FROM else "CLI",
            "heat_on": None, "heat_on_s": None, "ready_s": None, "heat_off_s": None,
            "end_reason": None, "end_text": None, "misses": 0, "changes": [],
            "log_closed": False, "simulated": bool(simulated)}

    @property
    def uuid(self):
        return self.data["uuid"]

    def heat_on(self, elapsed_s):
        if self.data["heat_on_s"] is None:
            self.data |= {"heat_on": _now(), "heat_on_s": round(elapsed_s, 1)}

    def ready(self, elapsed_s):
        if self.data["ready_s"] is None and self.data["heat_off_s"] is None:
            self.data["ready_s"] = round(elapsed_s, 1)

    def change(self, elapsed_s, user, version, setpoints, belt_hz):
        self.data["changes"].append({"at_s": round(elapsed_s, 1), "user": user,
                                     "version": version, "setpoints": setpoints,
                                     "belt_hz": belt_hz})

    def ended(self, elapsed_s, reason, text, misses):
        if self.data["heat_off_s"] is None:
            self.heat_on(elapsed_s)         # a fault during heat-on
            self.data |= {"heat_off_s": round(elapsed_s, 1), "end_reason": reason,
                          "end_text": text, "misses": misses}

    def close(self):
        self.data["log_closed"] = True

    def write(self):
        """Write the whole file again, so a reader never sees half of it. A full
        disk must not stop the control loop: the CSV log has the same facts.

        fsync before the rename, and of the folder after it: without them a
        power cut left the record empty (0 bytes) on the Pi, 2026-12-22."""
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            with open(tmp, "w") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            fd = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError as e:
            print(f"SESSION RECORD NOT WRITTEN: {e}", file=sys.stderr)


def _now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")
