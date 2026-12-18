"""The chart history: the zone and probe readings of the session in progress, from its CSV
log (written by opentorchd, see controller/oven/sessionlog.py). With it, a page opened during a
session shows the chart from heat-on, not only from when it was opened."""
import csv
import re
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings

WINDOW_S = 30 * 60
OPEN_PV = 400
DEVICE = re.compile(r'^(Z(?:[1-9]|1[0-2])|T[1-4])$')
LOG_NAME = re.compile(r'^session-(\d{8})-\d{6}(?:-\d+)?\.csv$')


def session_history(log_name, window_s=WINDOW_S):
    """{"Z1": [[epoch_ms, pv], ...], ..., "T1": [...]} for the last `window_s` of the log, or
    {} when there is no such log. Only a plain log name is accepted, never a path."""
    match = LOG_NAME.match(log_name or '')
    if not match:
        return {}
    path = Path(settings.OPENTORCH_LOG_DIR) / log_name
    try:
        f = open(path, newline='')
    except OSError:
        return {}
    day = datetime.strptime(match.group(1), '%Y%m%d')
    series = {}
    last_time = None
    with f:
        for row in csv.DictReader(f):
            device = row.get('device') or ''
            if not DEVICE.match(device) or not row.get('pv'):
                continue
            try:
                t = datetime.strptime(row['time'], '%H:%M:%S.%f').time()
                pv = int(float(row['pv']))
            except (KeyError, ValueError):
                continue
            if device.startswith('T') and (row.get('out') == '0' or pv > OPEN_PV):
                continue                        # an open probe socket reads about 1360 °C, OUT 0
            if last_time is not None and t < last_time:
                day += timedelta(days=1)       # the session went past midnight
            last_time = t
            stamp = datetime.combine(day, t).astimezone()
            series.setdefault(device, []).append([int(stamp.timestamp() * 1000), pv])
    if not series:
        return {}
    end = max(points[-1][0] for points in series.values())
    start = end - window_s * 1000
    return {device: [p for p in points if p[0] >= start] for device, points in series.items()}
