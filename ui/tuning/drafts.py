"""What can be done with a draft. The supervisor makes the safety decisions (rule 12: `set`
only for a draft session, the SV cap, the trip limits); these checks are there to give a clear
message before a request is sent."""
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from operator_view import supervisor
from profiles.models import OvenInfo

from .models import Draft, Revision

ZONES = 12


class TuneError(Exception):
    pass


def tune(version, user):
    """The open draft of a settings version: the one there is, or a new one (revision 1 = the
    version's values)."""
    draft = Draft.objects.filter(based_on=version, state=Draft.State.OPEN).first()
    if draft:
        return draft
    with transaction.atomic():
        draft = Draft.objects.create(profile=version.profile, name=version.name, based_on=version,
                                     zone_svs=list(version.zone_svs), belt_hz=version.belt_hz,
                                     created_by=user)
        Revision.objects.create(draft=draft, number=1, zone_svs=draft.zone_svs, belt_hz=draft.belt_hz,
                                changes=f'Copy of {version.name} v{version.version}', made_by=user)
    return draft


def running(draft, status):
    """True while a session of this draft heats."""
    return bool(status and status.get('heating') and (status.get('profile') or {}).get('source') == draft.source)


def start_profile(draft):
    """The profile for `start`: a draft, so `set` can change it during its session."""
    return {
        'name': f'{draft.profile.name}: {draft.name} (draft)',
        'setpoints': list(draft.zone_svs),
        'belt_hz': float(draft.belt_hz),
        'source': draft.source,
        'version': str(draft.revision),
        'draft': True,
        'paste_id': draft.profile.register_id,
    }


def check_values(svs, belt_hz):
    """(svs, Decimal belt) or TuneError. The limits of the oven type from Register; the
    supervisor checks its own again."""
    oven = OvenInfo.current()
    zones = oven.zone_count if oven else ZONES
    sv_max = oven.sv_max if oven else 280
    if not isinstance(svs, list) or len(svs) != zones:
        raise TuneError(f'Give {zones} setpoints.')
    for zone, sv in enumerate(svs, 1):
        if type(sv) is not int or not 0 <= sv <= sv_max:
            raise TuneError(f'Zone {zone}: the setpoint must be from 0 to {sv_max} °C.')
    try:
        hz = Decimal(str(belt_hz)).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        raise TuneError('The belt speed must be a number.') from None
    low, high = (oven.belt_hz_min, oven.belt_hz_max) if oven else (Decimal('0.5'), Decimal('60'))
    if not low <= hz <= high:
        raise TuneError(f'The belt speed must be from {low} to {high} Hz.')
    return svs, hz


def describe(old_svs, old_hz, new_svs, new_hz):
    parts = [f'Z{z} {a}→{b}' for z, (a, b) in enumerate(zip(old_svs, new_svs), 1) if a != b]
    if Decimal(old_hz) != Decimal(new_hz):
        parts.append(f'belt {Decimal(old_hz):.2f}→{Decimal(new_hz):.2f} Hz')
    return ', '.join(parts)


def apply(draft, svs, belt_hz, user, status):
    """A new revision. While a session of this draft heats, the supervisor gets it first
    (`set`); if it refuses, there is no new revision."""
    if draft.state != Draft.State.OPEN:
        raise TuneError(f'This draft is {draft.get_state_display().lower()}: it cannot be changed.')
    svs, hz = check_values(svs, belt_hz)
    changes = describe(draft.zone_svs, draft.belt_hz, svs, hz)
    if not changes:
        raise TuneError('Nothing has changed.')
    number = draft.revision + 1
    session_log = ''
    if running(draft, status):
        on_off = [z for z, (a, b) in enumerate(zip(draft.zone_svs, svs), 1) if (a == 0) != (b == 0)]
        if on_off:
            raise TuneError('A zone cannot be turned on or off during a session (zone '
                            + ', '.join(map(str, on_off)) + '). Stop, then change it.')
        zones = {str(z): b for z, (a, b) in enumerate(zip(draft.zone_svs, svs), 1) if a != b}
        fields = {'zones': zones, 'version': str(number), 'user': user}
        if hz != draft.belt_hz:
            fields['belt_hz'] = float(hz)
        try:
            supervisor.request('set', **fields)
        except supervisor.ServiceError as e:
            raise TuneError(f'The oven refused it: {e}') from None
        except (supervisor.ServiceLost, OSError) as e:
            raise TuneError(f'The OpenTorch service does not answer: {e}') from None
        session_log = (status.get('session') or {}).get('log') or ''
    with transaction.atomic():
        revision = Revision.objects.create(draft=draft, number=number, zone_svs=svs, belt_hz=hz,
                                           changes=changes, made_by=user, session_log=session_log)
        draft.zone_svs, draft.belt_hz, draft.revision = svs, hz, number
        draft.save()
    return revision


def start(draft, user, started_from):
    if draft.state == Draft.State.DISCARDED:
        raise TuneError('This draft is discarded.')
    return supervisor.request('start', profile=start_profile(draft), user=user, **{'from': started_from})


def save(draft, user, notes):
    """Save as version: no more changes, and queued for the upload to Register."""
    if draft.state != Draft.State.OPEN:
        raise TuneError('Only an open draft can be saved.')
    draft.state = Draft.State.SAVED
    draft.notes = notes.strip()
    draft.saved_by = user
    draft.saved_dt = timezone.now()
    draft.upload_state = Draft.Upload.WAITING
    draft.next_try_dt = None
    draft.save()


def discard(draft, status):
    if draft.state != Draft.State.OPEN:
        raise TuneError('Only an open draft can be discarded.')
    if running(draft, status):
        raise TuneError('Stop its session first.')
    draft.state = Draft.State.DISCARDED
    draft.save()
