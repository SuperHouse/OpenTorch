"""Probe passes: found in a session log by themselves (decided 2026-12-18, no Record / End
buttons), with the code of controller/profile_report.py, and compared with the paste
profile's target curve. A pass is a rise of probe T1 through 40 °C that reaches at least
MIN_PEAK; it ends when T1 falls below profile_report.END_C (100 °C) after its peak. The operator saves or discards each pass on the
calibration screen; a saved pass goes to Register (uploads.py)."""
from dataclasses import dataclass

import profile_report as report

from profiles.models import PasteProfile, SettingsVersion

from . import records
from .models import ProbePass

PROBE = 'T1'
MIN_PEAK = 100          # °C, as profile_report.py's default
MAX_POINTS = 600        # in the chart of one pass

# Register's ProbePass fields (register API.md, "Upload Probe Pass") from analyse()'s keys
REGISTER_FIELDS = [('ramp_avg', 'ramp_avg'), ('ramp_max', 'ramp_max'), ('soak_s', 'soak_time'),
                   ('tal_s', 'tal'), ('peak_c', 'peak'), ('t40_to_peak_s', 't40_to_peak'),
                   ('cool_max', 'cool_max')]


@dataclass
class Found:
    n: int                  # 1, 2, ... in the session
    start_s: float          # elapsed_s in the log
    end_s: float
    peak_s: float
    complete: bool          # the probe is below END_C after its peak, or the session has ended
    revision: int | None    # the draft revision that ran at 40 °C, None if not a draft
    measures: dict          # profile_report.analyse()
    trace: list             # [(elapsed s, °C)] of the pass

    @property
    def key(self):
        return round(self.start_s, 1)

    def register_measures(self):
        """The measures as Register's fields, rounded as Register keeps them."""
        out = {}
        for field, key in REGISTER_FIELDS:
            v = self.measures.get(key)
            out[field] = None if v is None else round(v, 2) if field in ('ramp_avg', 'ramp_max', 'cool_max') \
                else max(0, round(v))
        return out


def paste_for(session):
    """The PasteProfile that the session's settings belong to, or None."""
    profile = session.profile
    if profile.get('paste_id'):
        return PasteProfile.objects.filter(register_id=profile['paste_id']).first()
    if profile.get('source') == 'register' and str(profile.get('version', '')).isdigit():
        version = SettingsVersion.objects.filter(register_id=int(profile['version'])) \
            .select_related('profile').first()
        return version.profile if version else None
    return None


def target_for(paste):
    """profile_report.Target from a paste profile's five points, or None if they are not the
    phases START, HEAT, SOAK, SPIKE, COOL."""
    if paste is None:
        return None
    by_phase = {p['phase']: (p['temp_c'], p['time_s']) for p in paste.points}
    try:
        return report.Target(name=paste.name, liquidus=paste.liquidus_c, heat=by_phase['HEAT'],
                             soak=by_phase['SOAK'], spike=by_phase['SPIKE'], cool=by_phase['COOL'])
    except KeyError:
        return None


def revision_at(session, t):
    """The draft revision that ran at elapsed t, None for a session that is not a draft."""
    profile = session.profile
    if not profile.get('draft'):
        return None
    rev = int(profile['version']) if str(profile.get('version', '')).isdigit() else None
    for change in session.data.get('changes') or []:
        if change['at_s'] <= t and str(change.get('version', '')).isdigit():
            rev = int(change['version'])
    return rev


def find(session, target=None):
    """[Found] for every pass in the session's log."""
    path = records.log_dir() / session.log
    try:
        trace = report.read_trace(path, PROBE)
    except (OSError, KeyError):
        return []
    target = target or report.M8_SAC305
    found = []
    for n, (s, p, e) in enumerate(report.find_passes(trace, MIN_PEAK), 1):
        m = report.analyse(trace, s, p, e, target)
        complete = e < len(trace) - 1 or trace[e][1] < report.END_C or session.ended
        found.append(Found(n=n, start_s=trace[s][0], end_s=trace[e][0], peak_s=trace[p][0],
                           complete=complete, revision=revision_at(session, m['t40'] or trace[s][0]),
                           measures=m, trace=trace[s:e + 1]))
    return found


def with_state(found, log_name):
    """[(Found, ProbePass or None)]: what the operator did with each pass."""
    stored = {round(pp.start_s, 1): pp for pp in ProbePass.objects.filter(log_name=log_name)}
    return [(f, stored.get(f.key)) for f in found]


def comparison(found, target):
    """Rows for the calibration table: the measured value, the target from the curve, the
    difference (profile_report.comparison)."""
    return [{'label': label, 'unit': unit, 'decimals': nd, 'measured': got, 'target': aim, 'diff': diff}
            for label, _, unit, nd, got, aim, diff in report.comparison(found.measures, target)]


def chart(found, target):
    """The pass and the target curve on one time axis: the curve's time, with the pass moved
    so that its 40 °C point is where the curve passes 40 °C."""
    want = target.measures()
    shift = (found.measures['t40'] or found.start_s) - (want['t40'] or 0)
    step = max(1, len(found.trace) // MAX_POINTS)
    curve = [(0, report.START_C)] + [(s, c) for c, s in (target.heat, target.soak, target.spike, target.cool)]
    return {
        'measured': [[round(t - shift, 1), v] for t, v in found.trace[::step]],
        'target': [[s, c] for s, c in curve],
        'liquidus': target.liquidus,
    }
