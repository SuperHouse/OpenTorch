"""The operator view: the oven's state, zones and chart, live, and Start / Stop / Acknowledge.

- The page itself is rendered with the status at that moment. From then on the browser gets
  every poll round and state change from `events` (Server-Sent Events), relayed from the
  supervisor's socket.
- The page sends a heartbeat every 15 s (safety rule 11). Only a page with someone logged in
  counts, so `heartbeat` needs a login, and so does every command.
- Stop is sent from any state and is never refused here: the supervisor decides.
"""
import hashlib
import json

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from core.models import DeviceSettings
from profiles.models import ChosenProfile

from . import supervisor
from .layout import zone_tiles

HEARTBEAT_S = 15
SSE_RETRY_MS = 3000
RELAYED_EVENTS = {'status', 'poll', 'state', 'log'}


def _user_name(user):
    return user.email or user.get_username()


def profile_for_start(version):
    """The `start` request's profile (see controller/oven/profile.py) for a settings version.
    `version` is Register's id of the settings version, so that the session can be uploaded
    with it (step 4)."""
    return {
        'name': f'{version.profile.name}: {version.name} v{version.version}',
        'setpoints': list(version.zone_svs),
        'belt_hz': float(version.belt_hz),
        'source': 'register',
        'version': str(version.register_id),
        'draft': False,
        'paste_id': version.profile.register_id,
    }


def _chosen_profile_context(version):
    if not version:
        return None
    profile = version.profile
    return {
        'pk': version.pk,
        'registerId': version.register_id,
        'paste': profile.name,
        'settings': f'{version.name}, version {version.version}',
        'belt_hz': str(version.belt_hz),
        'sv_range': version.sv_range(),
        'points': profile.points,
        'liquidus': profile.liquidus_c,
        'peak': max(p['temp_c'] for p in profile.points),
    }


def page_context(request):
    """The context of the dashboard, also used by the Tune page (tuning/views.py)."""
    device_settings = DeviceSettings.get_solo()
    chosen = ChosenProfile.current()
    config = {
        'status': supervisor.status(),
        'chosen': _chosen_profile_context(chosen),
        'heartbeatS': HEARTBEAT_S,
        'timeZone': device_settings.timezone,
        'beltMmPerMinPerHz': float(device_settings.belt_mm_per_min_per_hz)
        if device_settings.belt_mm_per_min_per_hz else None,
        'chimes': {'ready': device_settings.ready_chime, 'fault': device_settings.fault_chime},
        'user': _user_name(request.user),
    }
    return {
        'config': config,
        'tiles': zone_tiles(),
        'chosen': chosen,
    }


@login_required
def operator_view(request):
    return render(request, 'operator_view/operator.html', page_context(request))


@login_required
def wall(request):
    """The view-only wall display (1920 x 1080, always dark). A login is needed (Jon,
    2026-12-18), but it sends no heartbeat, so it never keeps a session going (safety rule 11),
    and it has no controls."""
    context = page_context(request)
    context['config']['viewOnly'] = True
    return render(request, 'operator_view/wall.html', context)


@login_required
@require_GET
def status_json(request):
    st = supervisor.status()
    if st is None:
        return JsonResponse({'ok': False, 'error': 'opentorchd does not answer'}, status=503)
    return JsonResponse({'ok': True, 'status': st})


@login_required
@require_GET
def history_json(request):
    """The chart's history: the last 30 minutes of zone and probe PVs from opentorchd, in every
    state (issue #7). {"series": {"Z1": [[epoch_ms, pv or null], ...], ...}}; null is a gap
    (no reply, or an open probe). Empty when opentorchd does not answer."""
    h = supervisor.history() or {}
    times = h.get('times') or []
    series = {name: [[t, pv] for t, pv in zip(times, pvs)]
              for name, pvs in (h.get('series') or {}).items()}
    return JsonResponse({'series': series})


@login_required
@require_POST
def heartbeat(request):
    """One client for each browser login (its Django session), not for each page: a page
    that was left by a click in the menu otherwise stayed in opentorchd's count of open UIs for
    90 s (2026-12-28: up to 5 with only the kiosk). Two tabs of one browser count once."""
    browser = hashlib.sha256(request.session.session_key.encode()).hexdigest()[:12]
    client = f'ui:{_user_name(request.user)}:{browser}'
    return _command('heartbeat', timeout=supervisor.STATUS_TIMEOUT_S, client=client)


@login_required
@require_POST
def start(request):
    version = ChosenProfile.current()
    if version is None:
        return JsonResponse({'ok': False, 'error': 'Choose a profile first.'}, status=409)
    return _command('start', profile=profile_for_start(version), user=_user_name(request.user),
                    **{'from': started_from(request)})


def started_from(request):
    """KIOSK for the touchscreen (its browser runs on the oven's own computer), LAN for any
    other browser. For the session record and Register. Daphne serves the browsers directly;
    behind a proxy on the same computer every page would count as KIOSK."""
    return 'KIOSK' if request.META.get('REMOTE_ADDR') in ('127.0.0.1', '::1') else 'LAN'


@login_required
@require_POST
def stop(request):
    return _command('stop', user=_user_name(request.user))


@login_required
@require_POST
def reset(request):
    return _command('reset', user=_user_name(request.user))


def _command(cmd, timeout=supervisor.COMMAND_TIMEOUT_S, **fields):
    try:
        reply = supervisor.request(cmd, timeout=timeout, **fields)
    except supervisor.ServiceError as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=409)
    except (supervisor.ServiceLost, OSError) as e:
        return JsonResponse({'ok': False, 'error': f'The OpenTorch service does not answer: {e}'}, status=503)
    return JsonResponse({'ok': True, 'status': reply.get('status')})


def _sse(event, data):
    return f'event: {event}\ndata: {json.dumps(data, separators=(",", ":"))}\n\n'


async def events(request):
    """Server-Sent Events: the supervisor's status, poll rounds, state changes and log lines,
    as they come. When opentorchd does not answer, one `lost` event, and the stream ends; the
    browser connects again after SSE_RETRY_MS. An async view: it needs an ASGI server."""
    user = await request.auser()
    if not user.is_authenticated:
        return HttpResponse('Log in first.', status=403)

    async def stream():
        yield f'retry: {SSE_RETRY_MS}\n\n'
        events = supervisor.events()
        try:
            async for msg in events:
                name = msg.get('event')
                if name in RELAYED_EVENTS:
                    yield _sse(name, msg)
        except (supervisor.ServiceLost, supervisor.ServiceError, OSError, ValueError) as e:
            yield _sse('lost', {'error': str(e)})
        finally:
            # When the browser goes away, the server closes this generator. The inner one
            # can be closed by asyncio at the same time; its own finally closes the socket.
            try:
                await events.aclose()
            except RuntimeError:
                pass

    response = StreamingHttpResponse(stream(), content_type='text/event-stream')
    response['Cache-Control'] = 'no-cache'
    response['X-Accel-Buffering'] = 'no'
    return response
