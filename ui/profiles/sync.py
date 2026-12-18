"""Updates the local profile cache from Register. Used by the `sync_profiles` management command
(at start-up, and from a timer with --if-due) and by the "Update now" button: one code path.

The sync reads everything first, and changes the cache in one transaction only when both reads
worked. So a failed sync changes nothing, and the oven goes on with the cache it has."""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.models import DeviceSettings
from register_satellite.client import RegisterAPIError, RegisterClient

from .models import PHASES, OvenInfo, PasteProfile, SettingsVersion, SyncState

SYNC_MINUTES = {
    DeviceSettings.SyncInterval.EVERY_15_MINUTES: 15,
    DeviceSettings.SyncInterval.EVERY_HOUR: 60,
}

# A timer that starts the sync every few minutes is never exactly on time. Allow this much, so
# that "every 15 minutes" with a 5-minute timer is every 15 minutes, not every 20.
DUE_SLACK = timedelta(minutes=1)


class SyncError(Exception):
    """The sync did not work, and the cache is not changed. `offline` is True when Register
    could not be reached (a network error, a timeout, or no URL or key)."""

    def __init__(self, message, offline=False):
        super().__init__(message)
        self.offline = offline


@dataclass
class SyncResult:
    listed: int = 0             # versions in Register's list that the cache now has
    new: int = 0                # versions that the cache did not have before
    skipped: list = field(default_factory=list)     # one line for each version that was refused

    def summary(self):
        text = f"{self.listed} profile{'s' if self.listed != 1 else ''} from Register, {self.new} new."
        if self.skipped:
            text += f" {len(self.skipped)} skipped: see the list."
        return text


def sync_due(now=None):
    """True when the sync interval in the settings has passed since the last try. "At start-up
    only" is never due: start-up runs the sync without --if-due."""
    now = now or timezone.now()
    minutes = SYNC_MINUTES.get(DeviceSettings.get_solo().profile_sync_interval)
    if minutes is None:
        return False
    last = SyncState.get_solo().last_attempt_dt
    return last is None or now - last >= timedelta(minutes=minutes) - DUE_SLACK


def sync_profiles(client=None):
    """Gets the oven and its settings list from Register and updates the cache. Returns a
    SyncResult, or raises SyncError."""
    state = SyncState.get_solo()
    state.last_attempt_dt = timezone.now()
    state.save(update_fields=['last_attempt_dt'])

    try:
        client = client or RegisterClient.from_settings()
        oven = _parse_oven(client.get('reflow/oven/').json())
        listed = client.get('reflow/settings/').json()
        if not isinstance(listed, list):
            raise ValueError('the settings list is not a list')
    except RegisterAPIError as e:
        offline = e.status_code is None
        message = (f'Register cannot be reached: {e}' if offline
                   else f'Register refused the request ({e.status_code}): {e}')
        _record_error(state, message)
        raise SyncError(message, offline=offline) from e
    except (ValueError, KeyError, TypeError, InvalidOperation) as e:
        message = f'Register sent an answer that the oven cannot read: {e}'
        _record_error(state, message)
        raise SyncError(message) from e

    result = SyncResult()
    with transaction.atomic():
        OvenInfo.objects.update_or_create(pk=1, defaults=oven)

        seen = []
        for data in listed:
            problem = _version_problem(data, oven)
            if problem:
                result.skipped.append(f"{_describe(data)}: {problem}")
                continue
            version, created = store_version(data)
            result.new += created
            seen.append(version.pk)

        SettingsVersion.objects.filter(pk__in=seen).update(listed=True)
        SettingsVersion.objects.exclude(pk__in=seen).update(listed=False)
        result.listed = len(seen)

        state.last_success_dt = timezone.now()
        state.last_error = ''
        state.last_warnings = '\n'.join(result.skipped)
        state.save()

    return result


def store_version(data):
    """(SettingsVersion, created) for a settings version as Register gives it (with its
    paste profile). Check it with version_problem() first. A version never changes, so one
    that the cache has is not changed."""
    profile = _save_profile(data['profile'])
    return SettingsVersion.objects.get_or_create(
        register_id=data['id'],
        defaults={
            'settings_id': data['settings_id'],
            'name': data['name'],
            'oven_type_id': data['oven_type_id'],
            'version': data['version'],
            'created_dt': parse_datetime(data['created_dt']),
            'notes': data.get('notes') or '',
            'source': data['source'],
            'created_by': data.get('created_by') or '',
            'operator_email': data.get('operator_email') or '',
            'based_on_id': data.get('based_on_id'),
            'zone_svs': data['zone_svs'],
            'belt_hz': Decimal(str(data['belt_hz'])),
            'profile': profile,
        },
    )


def version_problem(data, oven):
    """Why a version from Register cannot run on this oven (an OvenInfo), or None."""
    return _version_problem(data, {'oven_type_id': oven.oven_type_id, 'zone_count': oven.zone_count,
                                   'sv_max': oven.sv_max, 'belt_hz_min': oven.belt_hz_min,
                                   'belt_hz_max': oven.belt_hz_max})


def _record_error(state, message):
    state.last_error = message
    state.save(update_fields=['last_error'])


def _parse_oven(data):
    oven_type = data['oven_type']
    layout = oven_type['zone_layout']
    zone_count = oven_type['zone_count']
    if sorted(z['zone'] for z in layout) != list(range(1, zone_count + 1)):
        raise ValueError('the zone layout does not have each zone once')
    return {
        'register_id': data['id'],
        'name': data['name'],
        'oven_type_id': oven_type['id'],
        'oven_type_name': oven_type['name'],
        'zone_count': zone_count,
        'zone_layout': layout,
        'sv_max': oven_type['sv_max'],
        'belt_hz_min': Decimal(str(oven_type['belt_hz_min'])),
        'belt_hz_max': Decimal(str(oven_type['belt_hz_max'])),
    }


def _save_profile(data):
    profile, _ = PasteProfile.objects.update_or_create(
        register_id=data['id'],
        defaults={
            'name': data['name'],
            'paste': data.get('paste') or '',
            'alloy': data.get('alloy') or '',
            'liquidus_c': data['liquidus_c'],
            'notes': data.get('notes') or '',
            'points': [{'phase': p['phase'], 'time_s': p['time_s'], 'temp_c': p['temp_c']}
                       for p in data['points']],
        },
    )
    return profile


def _describe(data):
    if isinstance(data, dict):
        return f"{data.get('name', '?')} v{data.get('version', '?')} (id {data.get('id', '?')})"
    return repr(data)[:60]


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _version_problem(data, oven):
    """Why a settings version from Register cannot be used on this oven, or None. Register
    checks the same things, so this is a second check against a change on either side. The
    supervisor checks the SVs again against its own limits before it heats."""
    try:
        for key in ('id', 'settings_id', 'version', 'oven_type_id'):
            if not _is_int(data.get(key)):
                return f'no {key}'
        if data['oven_type_id'] != oven['oven_type_id']:
            return 'it is for another type of oven'
        if data.get('source') not in SettingsVersion.Source.values:
            return 'unknown source'
        if parse_datetime(str(data.get('created_dt'))) is None:
            return 'no created_dt'
        svs = data.get('zone_svs')
        if not isinstance(svs, list) or len(svs) != oven['zone_count']:
            return f"zone_svs must have {oven['zone_count']} setpoints"
        for zone, sv in enumerate(svs, start=1):
            if not _is_int(sv) or sv < 0 or sv > oven['sv_max']:
                return f"zone {zone}: setpoint {sv!r} is not from 0 to {oven['sv_max']} °C"
        belt = Decimal(str(data.get('belt_hz')))
        if not oven['belt_hz_min'] <= belt <= oven['belt_hz_max']:
            return f"belt {belt} Hz is not from {oven['belt_hz_min']} to {oven['belt_hz_max']} Hz"
        return _profile_problem(data.get('profile'))
    except (InvalidOperation, TypeError, ValueError, AttributeError) as e:
        return f'cannot read it ({e})'


def _profile_problem(profile):
    if not isinstance(profile, dict) or not _is_int(profile.get('id')) or not profile.get('name'):
        return 'no paste profile'
    if not _is_int(profile.get('liquidus_c')):
        return 'the paste profile has no liquidus'
    points = profile.get('points')
    if not isinstance(points, list) or [p.get('phase') for p in points] != PHASES:
        return 'the target curve must have the points ' + ', '.join(PHASES)
    times = [p.get('time_s') for p in points]
    if not all(_is_int(t) for t in times) or times[0] != 0 \
            or any(b <= a for a, b in zip(times, times[1:])):
        return 'the target curve times must start at 0 s and go up'
    if not all(_is_int(p.get('temp_c')) for p in points):
        return 'the target curve has a temperature that is not a whole number'
    return None
