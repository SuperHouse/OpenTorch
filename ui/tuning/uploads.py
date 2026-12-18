"""The upload of a saved draft to Register (`POST reflow/settings/`, register/API.md "Upload
Oven Settings"), as the next version of its set. Part of the upload round in
oven_sessions/uploads.py, and sent before the sessions.

- 409 (the set has a newer version, a draft in Register, or the name is in use): Register
  changes nothing, so the draft goes again at once as a new set, "<name> (oven, 18 Dec)".
  Nothing is merged or overwritten (replacement-plan.md, "Tuning on the oven").
- 404 (the set was deleted in Register): the same, as a new set without based_on_id.
- 400 / 422: refused; the page shows Register's message.
- No answer or another error: try again later, as for sessions.
- The answer is the new version: it goes into the profile cache at once, so it can be chosen
  without waiting for the next sync."""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from core.models import DeviceSettings
from profiles.models import ChosenProfile, OvenInfo, SettingsVersion
from profiles.sync import store_version, version_problem
from register_satellite.client import RegisterAPIError

from .models import Draft

BACKOFF_MIN = [1, 2, 5, 10, 30, 60]
REFUSED_CODES = (400, 422)
NEW_SET_TRIES = 5


def payload(draft):
    data = {
        'zone_svs': list(draft.zone_svs),
        'belt_hz': float(draft.belt_hz),
        'notes': draft.notes,
        'operator_email': draft.saved_by if '@' in draft.saved_by else '',
    }
    base = draft.based_on
    if draft.new_set_name or base is None:
        data |= {'name': draft.new_set_name or draft.name, 'profile_id': draft.profile.register_id,
                 'based_on_id': base.register_id if base and not draft.set_gone else None}
    else:
        data |= {'settings_id': base.settings_id, 'based_on_id': base.register_id}
    return data


def new_set_name(draft):
    """"Trial 1 (oven, 18 Dec)", then "Trial 1 (oven, 18 Dec) 2", ... if that is in use too."""
    when = timezone.localtime(draft.saved_dt or timezone.now(), DeviceSettings.get_solo().tzinfo())
    first = f'{draft.name} (oven, {when.day} {when:%b})'
    if not draft.new_set_name:
        return first
    if draft.new_set_name == first:
        return f'{first} 2'
    head, _, n = draft.new_set_name.rpartition(' ')
    return f'{head} {int(n) + 1}' if n.isdigit() and head == first else f'{first} 2'


def waiting(now_too=False):
    drafts = Draft.objects.filter(upload_state=Draft.Upload.WAITING).select_related('profile', 'based_on')
    if not now_too:
        now = timezone.now()
        drafts = [d for d in drafts if d.next_try_dt is None or d.next_try_dt <= now]
    return list(drafts)


def send(draft, client):
    """One upload, with a second try as a new set after a 409 or 404. Returns False if
    Register could not be reached."""
    draft.attempts += 1
    draft.last_attempt_dt = timezone.now()
    for _ in range(NEW_SET_TRIES):
        try:
            answer = client.post('reflow/settings/', json=payload(draft)).json()
        except ValueError:
            return _retry(draft, 'Register gave an answer that is not JSON.')
        except RegisterAPIError as e:
            if e.status_code == 409:
                draft.new_set_name = new_set_name(draft)
                draft.last_error = f'Register: {e.message} Sent as a new set, "{draft.new_set_name}".'
                continue
            if e.status_code == 404 and not draft.set_gone:
                draft.set_gone = True
                draft.new_set_name = new_set_name(draft)
                draft.last_error = f'Its set is no longer in Register: sent as a new set, "{draft.new_set_name}".'
                continue
            if e.status_code in REFUSED_CODES:
                draft.upload_state = Draft.Upload.REFUSED
                draft.last_error = f'Register refused it: {e.message}'
                draft.next_try_dt = None
                draft.save()
                return True
            if e.status_code is None:
                _retry(draft, 'Register cannot be reached.')
                return False
            return _retry(draft, f'Register answered {e.status_code}: {e.message}')
        _store(draft, answer)
        return True
    return _retry(draft, f'Register refused {NEW_SET_TRIES} names for a new set.')


def _store(draft, answer):
    oven = OvenInfo.current()
    problem = version_problem(answer, oven) if oven else None
    with transaction.atomic():
        version = None
        if problem is None:
            version, _ = store_version(answer)
            # It is now the latest version of its set: the older ones leave the list, as at the
            # next sync.
            SettingsVersion.objects.filter(settings_id=version.settings_id).exclude(pk=version.pk) \
                .update(listed=False)
            SettingsVersion.objects.filter(pk=version.pk).update(listed=True)
            chosen = ChosenProfile.get_solo()
            if chosen.version_id and chosen.version.settings_id == version.settings_id:
                chosen.version = version                # "In use" follows its set
                chosen.save()
        draft.saved_version = version
        draft.upload_state = Draft.Upload.UPLOADED
        draft.next_try_dt = None
        if problem:
            draft.last_error = f'Uploaded, but the oven cannot use the answer: {problem}'
        elif not draft.new_set_name:
            draft.last_error = ''
        draft.save()


def _retry(draft, message):
    draft.last_error = message
    wait = BACKOFF_MIN[min(draft.attempts, len(BACKOFF_MIN)) - 1]
    draft.next_try_dt = timezone.now() + timedelta(minutes=wait)
    draft.save()
    return True


def try_again(draft):
    draft.upload_state = Draft.Upload.WAITING
    draft.next_try_dt = None
    draft.save()
