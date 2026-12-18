"""What the Settings page shows read only: the supervisor's safety limits (from opentorchd's
`config` request, so no browser can change them) and the system facts."""
import shutil
from datetime import datetime
from pathlib import Path

from django.conf import settings


def limit_rows(cfg):
    """[(label, value, note)] from opentorchd's config, in the words of the plan's safety rules."""
    if not cfg:
        return []
    lim = cfg['limits']
    minutes = cfg['ui_timeout_s'] / 60
    return [
        ('Highest SV', f"{lim['max_sv']} °C", 'Start and tuning changes above it are refused.'),
        ('Over-temperature trip', f"SV + {lim['overtemp_margin']} °C",
         'The highest SV of the zone and its neighbours, plus this margin (rule 2).'),
        ('Bus loss', f"{lim['comms_fail_polls']} failed polls",
         f"Of {lim['read_tries']} reads each, in a row: heaters off, fault (rule 3)."),
        ('Belt cool-down', f"below {lim['belt_cool_pv']} °C",
         'After heat-off the belt runs until every zone is below this (rule 10).'),
        ('Highest SV without the belt', f"{lim['max_sv_no_belt']} °C", ''),
        ('Highest belt speed', f"{lim['max_belt_hz']:g} Hz", ''),
        ('READY', f"±{lim['ready_band']} °C for {lim['ready_hold_s'] / 60:g} min",
         f"Lost at ±{lim['ready_lost_band']} °C for {lim['ready_lost_s']:g} s."),
        ('No-UI timeout', f"{minutes:g} min" if minutes >= 1 else f"{cfg['ui_timeout_s']:g} s",
         'A session stops when no logged-in page is open for this long (rule 11).'),
    ]


def started(cfg):
    """When opentorchd started, as a datetime, or None."""
    try:
        return datetime.fromisoformat(cfg['started'])
    except (TypeError, KeyError, ValueError):
        return None


def log_facts():
    """(number of session logs, free space in bytes) of the log folder, or (None, None)."""
    folder = Path(settings.OPENTORCH_LOG_DIR) if settings.OPENTORCH_LOG_DIR else None
    if not folder or not folder.is_dir():
        return None, None
    return len(list(folder.glob('session-*.csv'))), shutil.disk_usage(folder).free
