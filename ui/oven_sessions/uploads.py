"""The upload queue: each session that has ended goes to Register (`POST reflow/sessions/`,
register/API.md "Upload Session"), with its log. Run by `manage.py upload_sessions` from a
timer, and by "Upload now" on the Logs page.

- Register knows a session by its `session_uuid` (made by opentorchd at the start), so an
  upload can be sent again without harm.
- No answer, or an answer such as 401, 403 or 500: try again later, after 1, 2, 5, 10, 30 and
  then every 60 minutes.
- 400 or 422: Register refuses the values, and sending them again does not help. The session
  is kept as Refused, with Register's message, until someone chooses "Try again".
- Saved probe passes go in the upload of their session; a pass saved after its session was
  uploaded goes on its own (`POST reflow/sessions/<uuid>/passes/`), with the same retries.
- Nothing is deleted from the oven after an upload."""
import json
from dataclasses import dataclass, field
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from register_satellite.client import RegisterAPIError, RegisterClient

from operator_view import supervisor
from profiles.models import SettingsVersion

from tuning import uploads as settings_uploads

from . import records
from .models import ProbePass, Upload

BACKOFF_MIN = [1, 2, 5, 10, 30, 60]
REFUSED_CODES = (400, 422)

END_REASONS = {'stopped': 'STOPPED', 'fault': 'FAULT', 'no UI': 'NO_UI'}


_ASK = object()


def scan(status=_ASK):
    """Make an Upload for each session that has ended and has none yet. A session is for
    Register if its settings came from Register; any other is local only. Returns the new
    Uploads. `status`: opentorchd's status, None if it does not answer; asked if not given."""
    if status is _ASK:
        status = supervisor.status()
    known = set(Upload.objects.values_list('log_name', flat=True))
    made = []
    for session in records.all_sessions():
        if session.log in known or records.state(session, status) != records.ENDED:
            continue
        reason = local_only_reason(session)
        made.append(Upload.objects.create(
            log_name=session.log, session_uuid=session.uuid,
            state=Upload.State.LOCAL if reason else Upload.State.WAITING, last_error=reason))
        if reason:      # passes saved during the session cannot go to Register either
            ProbePass.objects.filter(log_name=session.log, state=ProbePass.State.SAVED) \
                .update(upload_state=ProbePass.Upload.LOCAL)
    return made


def local_only_reason(session):
    """Why the session is not uploaded, or '' if it is. Uploaded: settings from Register, and
    drafts (they have the paste profile's Register id). Not uploaded: a session of the
    simulated oven, and a session from `ovenctl.py heat`, which has no paste profile in
    Register to belong to."""
    profile = session.profile
    if session.data.get('simulated'):
        return 'It ran on the simulated oven.'
    if is_draft(profile):
        return '' if profile.get('paste_id') else 'This draft session has no paste profile.'
    if profile.get('source') != 'register' or not str(profile.get('version', '')).isdigit():
        return 'Its settings are not from Register, so it has no profile there.'
    return ''


def is_draft(profile):
    return str(profile.get('source', '')).startswith('draft:')


def payload(session):
    """The `data` part of the upload, for a completed session (records.completed())."""
    d, profile = session.data, session.profile
    # A draft has no version in Register (settings_version_id null): its paste profile says
    # where the session belongs. Its revisions are in `revisions`.
    version_id = None if is_draft(profile) else int(profile['version'])
    paste_id = profile.get('paste_id')
    if paste_id is None and version_id is not None:
        local = SettingsVersion.objects.filter(register_id=version_id).select_related('profile').first()
        paste_id = local.profile.register_id if local else None
    revisions = [{
        'revision': int(c['version']) if str(c.get('version', '')).isdigit() else n,
        'at_s': c['at_s'],
        'zone_svs': c['setpoints'],
        'belt_hz': c['belt_hz'] or 0.0,
    } for n, c in enumerate(d.get('changes') or [], 1)]
    reason = END_REASONS.get(d['end_reason'], 'STOPPED')
    return {
        'session_uuid': d['uuid'],
        'settings_version_id': version_id,
        'profile_id': paste_id,
        'settings_snapshot': {
            'name': profile.get('name', ''),
            'draft': bool(profile.get('draft')),
            'zone_svs': profile['setpoints'],
            'belt_hz': profile.get('belt_hz') or 0.0,       # null: the belt was not run
            'revisions': revisions,
        },
        'operator_email': d['user'] if '@' in (d.get('user') or '') else '',
        'started_from': d.get('from') or 'CLI',
        'heat_on_dt': session.heat_on_dt().isoformat(),
        'ready_dt': session.ready_dt().isoformat() if d.get('ready_s') is not None else None,
        'heat_off_dt': session.heat_off_dt().isoformat(),
        'end_reason': reason,
        # The reason for any end other than an operator's stop, e.g. "opentorchd stopped".
        'fault_reason': '' if d['end_reason'] == 'stopped' else (d.get('end_text') or ''),
        'bus_misses': d.get('misses') or 0,
        'passes': [pp.register_data() for pp in _passes_to_send(d['log'])],
    }


def _passes_to_send(log_name):
    return list(ProbePass.objects.filter(log_name=log_name, state=ProbePass.State.SAVED,
                                         upload_state=ProbePass.Upload.WAITING))


@dataclass
class Result:
    settings: list = field(default_factory=list)      # saved drafts that went to Register
    passes: list = field(default_factory=list)        # probe passes sent on their own
    uploaded: list = field(default_factory=list)
    refused: list = field(default_factory=list)
    failed: list = field(default_factory=list)
    error: str = ''                     # the last error, when Register could not be reached

    def summary(self):
        parts = []
        if self.settings:
            n = len(self.settings)
            parts.append(f'{n} saved draft{"s" if n != 1 else ""} sent')
        if self.uploaded:
            parts.append(f'{len(self.uploaded)} uploaded')
        if self.passes:
            n = len(self.passes)
            parts.append(f'{n} probe pass{"es" if n != 1 else ""} sent')
        if self.refused:
            parts.append(f'{len(self.refused)} refused by Register')
        if self.failed:
            parts.append(f'{len(self.failed)} to try again later')
        text = ', '.join(parts) or 'Nothing to upload'
        return text + (f' ({self.error.rstrip(".")})' if self.error else '') + '.'


def upload_waiting(client=None, now_too=False, status=_ASK):
    """Scan, then send each waiting session whose time has come (with now_too: every waiting
    session). Stops at the first network error: the others would fail the same way.
    With OPENTORCH_UPLOADS off (a test device), nothing is sent: everything stays waiting."""
    scan(status=status)
    result = Result()
    if not settings.OPENTORCH_UPLOADS:
        result.error = 'uploads are off on this device'
        return result
    client = client or RegisterClient.from_settings()
    # Settings first: Register wants a version before the sessions that name it.
    for draft in settings_uploads.waiting(now_too):
        ok = settings_uploads.send(draft, client)
        if draft.upload_state == draft.Upload.UPLOADED:
            result.settings.append(draft)
        elif draft.upload_state == draft.Upload.REFUSED:
            result.refused.append(draft)
        else:
            result.failed.append(draft)
            if not ok:
                result.error = draft.last_error
                return result
    now = timezone.now()
    waiting = Upload.objects.filter(state=Upload.State.WAITING).order_by('log_name')
    if not now_too:
        waiting = [u for u in waiting if u.next_try_dt is None or u.next_try_dt <= now]
    for upload in waiting:
        ok = send(upload, client)
        if upload.state == Upload.State.UPLOADED:
            result.uploaded.append(upload)
        elif upload.state == Upload.State.REFUSED:
            result.refused.append(upload)
        else:
            result.failed.append(upload)
            if not ok:
                result.error = upload.last_error
                return result
    # Passes saved after their session was uploaded
    uploaded = {u.log_name: u.session_uuid for u in Upload.objects.filter(state=Upload.State.UPLOADED)}
    for pp in ProbePass.objects.filter(state=ProbePass.State.SAVED, upload_state=ProbePass.Upload.WAITING,
                                       log_name__in=list(uploaded)):
        if not now_too and pp.next_try_dt and pp.next_try_dt > now:
            continue
        ok = send_pass(pp, uploaded[pp.log_name], client)
        if pp.upload_state == ProbePass.Upload.UPLOADED:
            result.passes.append(pp)
        elif pp.upload_state == ProbePass.Upload.REFUSED:
            result.refused.append(pp)
        else:
            result.failed.append(pp)
            if not ok:
                result.error = pp.last_error
                return result
    return result


def send(upload, client):
    """One try. Returns False if Register could not be reached."""
    upload.attempts += 1
    upload.last_attempt_dt = timezone.now()
    session = records.read(upload.log_name)
    if session is None:
        _refuse(upload, 'The session record is missing or cannot be read.')
        return True
    data = payload(records.completed(session))
    sent_passes = _passes_to_send(upload.log_name)
    try:
        with open(records.log_dir() / upload.log_name, 'rb') as log:
            response = client.post('reflow/sessions/', data={'data': json.dumps(data)},
                                   files={'log_file': (upload.log_name, log, 'text/csv')})
        answer = response.json()
    except OSError as e:
        _refuse(upload, f'The log cannot be read: {e}')
        return True
    except ValueError:
        _retry(upload, 'Register gave an answer that is not JSON.')
        return True
    except RegisterAPIError as e:
        if e.status_code in REFUSED_CODES:
            _refuse(upload, f'Register refused it: {_short(e.message)}')
            return True
        if e.status_code is None:
            # The message of requests is long and technical (host, port, the whole URL).
            _retry(upload, 'Register cannot be reached.' if e.message.startswith('Could not reach')
                   else e.message)
            return False
        _retry(upload, f'Register answered {e.status_code}: {_short(e.message)}')
        return True
    upload.state = Upload.State.UPLOADED
    upload.register_id = answer.get('id')
    upload.uploaded_dt = timezone.now()
    upload.last_error = ''
    upload.next_try_dt = None
    upload.save()
    ProbePass.objects.filter(pk__in=[pp.pk for pp in sent_passes]) \
        .update(upload_state=ProbePass.Upload.UPLOADED, last_error='')
    return True


def send_pass(pp, session_uuid, client):
    """A pass saved after its session went to Register. Returns False if Register could not
    be reached."""
    pp.attempts += 1
    try:
        answer = client.post(f'reflow/sessions/{session_uuid}/passes/', json=pp.register_data()).json()
    except ValueError:
        return _retry_pass(pp, 'Register gave an answer that is not JSON.')
    except RegisterAPIError as e:
        if e.status_code in REFUSED_CODES:
            pp.upload_state = ProbePass.Upload.REFUSED
            pp.last_error = f'Register refused it: {_short(e.message)}'
            pp.next_try_dt = None
            pp.save()
            return True
        if e.status_code is None:
            _retry_pass(pp, 'Register cannot be reached.')
            return False
        # 404: Register does not have the session (yet)
        return _retry_pass(pp, f'Register answered {e.status_code}: {_short(e.message)}')
    pp.upload_state = ProbePass.Upload.UPLOADED
    pp.register_id = answer.get('id')
    pp.last_error = ''
    pp.next_try_dt = None
    pp.save()
    return True


def _retry_pass(pp, message):
    pp.last_error = message
    wait = BACKOFF_MIN[min(pp.attempts, len(BACKOFF_MIN)) - 1]
    pp.next_try_dt = timezone.now() + timedelta(minutes=wait)
    pp.save()
    return True


def pass_upload_state(log_name):
    """The upload state a pass gets when it is saved: it waits for its session, or goes on
    its own; LOCAL when its session is not for Register."""
    upload = Upload.objects.filter(log_name=log_name).first()
    if upload and upload.state == Upload.State.LOCAL:
        return ProbePass.Upload.LOCAL
    return ProbePass.Upload.WAITING


def _short(text, limit=300):
    """An error page from a server can be a whole HTML page."""
    text = ' '.join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _retry(upload, message):
    upload.last_error = message
    wait = BACKOFF_MIN[min(upload.attempts, len(BACKOFF_MIN)) - 1]
    upload.next_try_dt = timezone.now() + timedelta(minutes=wait)
    upload.save()


def _refuse(upload, message):
    upload.state = Upload.State.REFUSED
    upload.last_error = message
    upload.next_try_dt = None
    upload.save()


def try_again(upload):
    """"Try again" for a refused upload, after the cause was fixed (in Register, say)."""
    upload.state = Upload.State.WAITING
    upload.next_try_dt = None
    upload.save()


def waiting_count():
    from tuning.models import Draft
    return Upload.objects.filter(state=Upload.State.WAITING).count() \
        + Draft.objects.filter(upload_state=Draft.Upload.WAITING).count() \
        + ProbePass.objects.filter(state=ProbePass.State.SAVED, upload_state=ProbePass.Upload.WAITING) \
        .exclude(log_name__in=Upload.objects.filter(state=Upload.State.WAITING).values('log_name')).count()
