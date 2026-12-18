"""The upload queue: each session that has ended goes to Register (`POST reflow/sessions/`,
register/API.md "Upload Session"), with its log. Run by `manage.py upload_sessions` from a
timer, and by "Upload now" on the Logs page.

- Register knows a session by its `session_uuid` (made by opentorchd at the start), so an
  upload can be sent again without harm.
- No answer, or an answer such as 401, 403 or 500: try again later, after 1, 2, 5, 10, 30 and
  then every 60 minutes.
- 400 or 422: Register refuses the values, and sending them again does not help. The session
  is kept as Refused, with Register's message, until someone chooses "Try again".
- Nothing is deleted from the oven after an upload."""
import json
from dataclasses import dataclass, field
from datetime import timedelta

from django.utils import timezone

from register_satellite.client import RegisterAPIError, RegisterClient

from operator_view import supervisor
from profiles.models import SettingsVersion

from . import records
from .models import Upload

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
    return made


def local_only_reason(session):
    """Why the session is not uploaded, or '' if it is. Until tuning comes (Phase 4 step 5),
    only settings from Register are uploaded: a session from `ovenctl.py heat --sv` or a TOML
    file has no paste profile in Register to belong to."""
    profile = session.profile
    if profile.get('source') != 'register' or not str(profile.get('version', '')).isdigit():
        return 'Its settings are not from Register, so it has no profile there.'
    return ''


def payload(session):
    """The `data` part of the upload, for a completed session (records.completed())."""
    d, profile = session.data, session.profile
    version_id = int(profile['version'])
    local = SettingsVersion.objects.filter(register_id=version_id).select_related('profile').first()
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
        'profile_id': local.profile.register_id if local else None,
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
        'passes': [],
    }


@dataclass
class Result:
    uploaded: list = field(default_factory=list)
    refused: list = field(default_factory=list)
    failed: list = field(default_factory=list)
    error: str = ''                     # the last error, when Register could not be reached

    def summary(self):
        parts = []
        if self.uploaded:
            parts.append(f'{len(self.uploaded)} uploaded')
        if self.refused:
            parts.append(f'{len(self.refused)} refused by Register')
        if self.failed:
            parts.append(f'{len(self.failed)} to try again later')
        text = ', '.join(parts) or 'Nothing to upload'
        return text + (f' ({self.error.rstrip(".")})' if self.error else '') + '.'


def upload_waiting(client=None, now_too=False, status=_ASK):
    """Scan, then send each waiting session whose time has come (with now_too: every waiting
    session). Stops at the first network error: the others would fail the same way."""
    scan(status=status)
    client = client or RegisterClient.from_settings()
    now = timezone.now()
    waiting = Upload.objects.filter(state=Upload.State.WAITING).order_by('log_name')
    if not now_too:
        waiting = [u for u in waiting if u.next_try_dt is None or u.next_try_dt <= now]
    result = Result()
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
                break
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
    return True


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
    return Upload.objects.filter(state=Upload.State.WAITING).count()
