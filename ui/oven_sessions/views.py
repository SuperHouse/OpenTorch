"""The Logs page (the session history): the sessions on the left, the selected one on the right with its facts,
chart and upload state."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.models import DeviceSettings
from operator_view import supervisor
from operator_view.layout import ZONE_COLORS

from . import records, uploads
from .models import Upload

FILTERS = [('all', 'All'), ('faults', 'Faults'), ('not-uploaded', 'Not uploaded')]
STARTED_FROM = {'KIOSK': 'Touchscreen', 'LAN': 'Browser', 'CLI': 'Command line'}


def _end(session, state):
    """(kind, text) for how the session ended: kind is for the badge colour."""
    if state == records.RUNNING:
        return 'running', 'In progress'
    if state == records.UNKNOWN and not session.ended:
        return 'unknown', 'Not known: opentorchd does not answer'
    d = session.data
    reason, text = d.get('end_reason'), d.get('end_text') or ''
    if session.cut_short:
        return 'fault', 'Cut short: ' + records.CUT_SHORT
    if reason == 'fault':
        return 'fault', f'Fault: {text}'
    if reason == 'no UI':
        return 'no-ui', 'Stopped: no open UI for 5 minutes'
    if reason == 'service stopped':
        return 'stopped', 'Stopped: opentorchd was stopped'
    by = text[len('stop by '):] if text.startswith('stop by ') else ''
    return 'stopped', f'Stopped by {by}' if by else 'Stopped'


def _upload_label(upload, state):
    if upload:
        return upload.state, upload.get_state_display()
    return ('', 'Not yet') if state != records.ENDED else (Upload.State.WAITING, 'Waiting')


def _row(session, status, uploads_by_log):
    state = records.state(session, status)
    if state == records.ENDED:
        session = records.completed(session)
    kind, text = _end(session, state)
    upload = uploads_by_log.get(session.log)
    upload_kind, upload_text = _upload_label(upload, state)
    return {
        'session': session,
        'state': state,
        'log': session.log,
        'heat_on': session.heat_on_dt(),
        'heating_min': round(session.heating_s() / 60) if session.ended else None,
        'end_kind': kind,
        'end_text': text,
        'profile_name': session.profile.get('name', ''),
        'upload': upload,
        'upload_kind': upload_kind,
        'upload_text': upload_text,
    }


def _matches(row, wanted):
    if wanted == 'faults':
        return row['end_kind'] == 'fault'
    if wanted == 'not-uploaded':
        return row['state'] == records.ENDED and row['upload_kind'] != Upload.State.UPLOADED
    return True


@login_required
def session_list(request):
    status = supervisor.status()
    uploads.scan(status=status)
    uploads_by_log = {u.log_name: u for u in Upload.objects.all()}
    rows = [_row(s, status, uploads_by_log) for s in records.all_sessions()]
    wanted = request.GET.get('f', 'all')
    if wanted not in dict(FILTERS):
        wanted = 'all'
    shown = [r for r in rows if _matches(r, wanted)]
    selected = next((r for r in rows if r['log'] == request.GET.get('log')), None) \
        or (shown[0] if shown else None)

    device_settings = DeviceSettings.get_solo()
    context = {
        'rows': shown,
        'filters': FILTERS,
        'filter': wanted,
        'selected': selected,
        'device_tz': device_settings.tzinfo(),
        'waiting': uploads.waiting_count(),
        'service_lost': status is None,
    }
    if selected:
        session = selected['session']
        profile = session.profile
        svs = [sv for sv in profile.get('setpoints', []) if sv]
        context['facts'] = {
            'from': STARTED_FROM.get(session.data.get('from'), session.data.get('from') or ''),
            'ready_after_min': round(session.ready_after_s() / 60) if session.ready_after_s() is not None else None,
            'heat_off': session.heat_off_dt() if session.ended else None,
            'sv_range': f'{min(svs)}–{max(svs)} °C' if svs else 'none',
            'belt_hz': profile.get('belt_hz'),
            'changes': len(session.data.get('changes') or []),
        }
        data = records.chart(session)
        if data:
            markers = [[0, 'Heat on']]
            if session.ready_after_s() is not None:
                markers.append([round(session.ready_after_s() / 60, 3), 'Ready'])
            for n, change in enumerate(session.data.get('changes') or [], 1):
                markers.append([round((change['at_s'] - session.data['heat_on_s']) / 60, 3),
                                f"Rev {change.get('version') or n}"])
            if session.ended:
                markers.append([round(session.heating_s() / 60, 3),
                                'Fault' if selected['end_kind'] == 'fault' else 'Heat off'])
            context['chart'] = {
                'zones': data['zones'],
                'probes': data['probes'],
                'colors': {f'Z{n}': ZONE_COLORS[(n - 1) % len(ZONE_COLORS)] for n in range(1, 13)},
                'markers': markers,
                'setpoints': profile.get('setpoints', []),
            }
    return render(request, 'oven_sessions/session_list.html', context)


def _back(request, log_name=''):
    url = reverse('oven_sessions:list')
    f = request.POST.get('f', '')
    query = [f'f={f}'] if f in dict(FILTERS) else []
    if records.LOG_NAME.match(log_name or ''):
        query.append(f'log={log_name}')
    return redirect(url + ('?' + '&'.join(query) if query else ''))


@login_required
@require_POST
def upload_now(request):
    """Send every waiting session now, without waiting for its next try."""
    result = uploads.upload_waiting(now_too=True)
    level = messages.success if not (result.failed or result.refused) else messages.warning
    level(request, result.summary())
    return _back(request, request.POST.get('log', ''))


@login_required
@require_POST
def try_again(request, log_name):
    """For a refused upload, once the cause is fixed: send it again now."""
    upload = get_object_or_404(Upload, log_name=log_name, state=Upload.State.REFUSED)
    uploads.try_again(upload)
    result = uploads.upload_waiting(now_too=True)
    upload.refresh_from_db()
    if upload.state == Upload.State.UPLOADED:
        messages.success(request, 'Uploaded.')
    else:
        messages.warning(request, f'Not uploaded: {upload.last_error}' if upload.last_error else result.summary())
    return _back(request, log_name)


@login_required
def log_file(request, log_name):
    """The CSV log, to open in a spreadsheet or with profile_report.py."""
    if not records.LOG_NAME.match(log_name):
        raise Http404
    try:
        f = open(records.log_dir() / log_name, 'rb')
    except OSError:
        raise Http404 from None
    return FileResponse(f, as_attachment=True, filename=log_name, content_type='text/csv')
