"""The sessions as opentorchd recorded them: for each session a CSV log and a JSON record
beside it (controller/oven/sessionrecord.py). These files are the history. The database
only remembers what was uploaded to Register (models.Upload).

Only a plain file name is accepted from a request, never a path."""
import csv
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings

LOG_NAME = re.compile(r'^session-\d{8}-\d{6}(?:-\d+)?\.csv$')
FORMAT = 1
DEVICE = re.compile(r'^(Z(?:[1-9]|1[0-2])|T[1-4])$')
OPEN_PV = 400           # an open probe socket reads about 1360 °C with OUT 0
CHART_POINTS = 600      # most points per line: more than the chart has pixels

# The session is still going (heating or cooling), it has ended, or that cannot be told now
# (opentorchd does not answer).
RUNNING, ENDED, UNKNOWN = 'RUNNING', 'ENDED', 'UNKNOWN'

CUT_SHORT = 'opentorchd ended during the session, so the end was not recorded'


def log_dir():
    return Path(settings.OPENTORCH_LOG_DIR)


@dataclass
class Session:
    """One session record, read from its JSON file."""
    data: dict
    cut_short: bool = False

    @property
    def log(self):
        return self.data['log']

    @property
    def uuid(self):
        return self.data['uuid']

    @property
    def profile(self):
        return self.data.get('profile') or {}

    @property
    def ended(self):
        return self.data.get('heat_off_s') is not None

    def heat_on_dt(self):
        """The wall-clock time at heat-on, with its UTC offset."""
        return datetime.fromisoformat(self.data['heat_on'])

    def at(self, elapsed_s):
        """The wall-clock time of a row of the log. From heat-on and the time since then, so
        that a jump of the clock during the session does not move it."""
        if elapsed_s is None:
            return None
        return self.heat_on_dt() + timedelta(seconds=elapsed_s - self.data['heat_on_s'])

    def ready_dt(self):
        return self.at(self.data.get('ready_s'))

    def heat_off_dt(self):
        return self.at(self.data.get('heat_off_s'))

    def heating_s(self):
        if not self.ended:
            return None
        return self.data['heat_off_s'] - self.data['heat_on_s']

    def ready_after_s(self):
        if self.data.get('ready_s') is None:
            return None
        return self.data['ready_s'] - self.data['heat_on_s']


def read(log_name):
    """The Session of a log, or None: a name that is not a session log, no record (a log from
    before 2026-12-18, or a start that was refused), or a record that cannot be read."""
    if not LOG_NAME.match(log_name or ''):
        return None
    try:
        data = json.loads((log_dir() / log_name).with_suffix('.json').read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get('format') != FORMAT or data.get('log') != log_name \
            or not data.get('uuid') or data.get('heat_on') is None:
        return None
    return Session(data)


def all_sessions():
    """Every session with a record, newest first."""
    try:
        names = sorted((p.with_suffix('.csv').name for p in log_dir().glob('session-*.json')),
                       reverse=True)
    except OSError:
        return []
    return [s for s in map(read, names) if s]


def state(session, status):
    """RUNNING, ENDED or UNKNOWN. `status` is opentorchd's status, or None when it does not
    answer. A record that was never closed belongs to the session going on now, or it was cut
    short (opentorchd was killed, or the computer stopped)."""
    if session.data.get('log_closed'):
        return ENDED
    if status is None:
        return UNKNOWN
    now = status.get('session') or {}
    if now.get('log') == session.log and (status.get('heating') or status.get('logging')):
        return RUNNING
    return ENDED


def completed(session):
    """The session with an end. A session that was cut short gets the time of the last row of
    its log as heat-off, and ends as a fault."""
    if session.ended:
        return session
    data = dict(session.data)
    last = last_elapsed_s(session.log)
    data['heat_off_s'] = max(last if last is not None else data['heat_on_s'], data['heat_on_s'])
    data['end_reason'] = 'fault'
    data['end_text'] = CUT_SHORT
    return Session(data, cut_short=True)


def last_elapsed_s(log_name):
    path = log_dir() / log_name
    last = None
    try:
        with open(path, newline='') as f:
            for row in csv.DictReader(f):
                try:
                    last = float(row['elapsed_s'])
                except (KeyError, TypeError, ValueError):
                    continue
    except OSError:
        return None
    return last


def chart(session):
    """{'zones': {'Z1': [[min, °C], ...]}, 'probes': {'T1': [...]}, 'events': [[min, text]]},
    with the time in minutes from heat-on. A line has at most CHART_POINTS points."""
    on_s = session.data['heat_on_s']
    lines, events = {}, []
    try:
        with open(log_dir() / session.log, newline='') as f:
            for row in csv.DictReader(f):
                try:
                    t = round((float(row['elapsed_s']) - on_s) / 60, 3)
                except (KeyError, TypeError, ValueError):
                    continue
                note = row.get('note') or ''
                if row.get('state') == 'event':
                    events.append([t, note])
                    continue
                device = row.get('device') or ''
                if not DEVICE.match(device) or note.startswith('miss:'):
                    continue
                try:
                    pv = int(float(row['pv']))
                except (KeyError, TypeError, ValueError):
                    continue
                if device.startswith('T') and (row.get('out') == '0' or pv > OPEN_PV):
                    continue
                lines.setdefault(device, []).append([t, pv])
    except OSError:
        return None
    thin = {name: points[::len(points) // CHART_POINTS + 1] for name, points in lines.items()}
    return {
        'zones': {n: p for n, p in thin.items() if n.startswith('Z')},
        'probes': {n: p for n, p in thin.items() if n.startswith('T')},
        'events': events,
    }
