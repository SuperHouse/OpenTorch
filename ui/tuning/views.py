"""The Tune page: the dashboard with a draft in place of the chosen profile. Start runs the
draft; the SVs and the belt speed can be stepped and applied as a new revision, also during the
draft's own session (safety rule 12: the supervisor checks each change)."""
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from operator_view import supervisor
from operator_view.views import _command, _user_name, page_context, started_from
from profiles.models import OvenInfo, SettingsVersion

from . import drafts
from .models import Draft


@login_required
@require_POST
def tune_version(request, version_pk):
    """"Tune" on the Profiles page: the open draft of this version, or a new one."""
    version = get_object_or_404(SettingsVersion, pk=version_pk)
    draft = drafts.tune(version, _user_name(request.user))
    return redirect('tuning:page', pk=draft.pk)


@login_required
def tune_page(request, pk):
    draft = get_object_or_404(Draft.objects.select_related('profile', 'based_on'), pk=pk)
    context = page_context(request)
    oven = OvenInfo.current()
    is_open = draft.state == Draft.State.OPEN
    context['config']['start'] = {
        'url': reverse('tuning:start', args=[draft.pk]),
        'ok': draft.state != Draft.State.DISCARDED,
        'text': f'Runs this draft, rev {draft.revision}.' + (' Changes apply at once.' if is_open else ''),
    }
    context['config']['tune'] = {
        'id': draft.pk,
        'source': draft.source,
        'open': is_open,
        'revision': draft.revision,
        'svs': draft.zone_svs,
        'beltHz': float(draft.belt_hz),
        'svMax': oven.sv_max if oven else 280,
        'beltMin': float(oven.belt_hz_min) if oven else 0.5,
        'beltMax': float(oven.belt_hz_max) if oven else 60,
        'applyUrl': reverse('tuning:apply', args=[draft.pk]),
    }
    context.update({
        'draft': draft,
        'revisions': list(draft.revisions.order_by('-number')[:5]),
        'revision_count': draft.revisions.count(),
    })
    return render(request, 'tuning/tune.html', context)


@login_required
@require_POST
def apply(request, pk):
    """A new revision: JSON {"zone_svs": [...], "belt_hz": 5.9} in the `data` field."""
    draft = get_object_or_404(Draft, pk=pk)
    try:
        data = json.loads(request.POST.get('data', ''))
        revision = drafts.apply(draft, data.get('zone_svs'), data.get('belt_hz'),
                                _user_name(request.user), supervisor.status())
    except (ValueError, AttributeError):
        return JsonResponse({'ok': False, 'error': 'The changes cannot be read.'}, status=400)
    except drafts.TuneError as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=409)
    return JsonResponse({'ok': True, 'revision': revision.number, 'changes': revision.changes,
                         'session': bool(revision.session_log)})


@login_required
@require_POST
def start(request, pk):
    draft = get_object_or_404(Draft, pk=pk)
    if draft.state == Draft.State.DISCARDED:
        return JsonResponse({'ok': False, 'error': 'This draft is discarded.'}, status=409)
    return _command('start', profile=drafts.start_profile(draft), user=_user_name(request.user),
                    **{'from': started_from(request)})


@login_required
@require_POST
def save(request, pk):
    draft = get_object_or_404(Draft, pk=pk)
    try:
        drafts.save(draft, _user_name(request.user), request.POST.get('notes', ''))
    except drafts.TuneError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f'Saved. It goes to Register as the next version of {draft.name}; '
                                  'the Logs page shows the upload.')
    return redirect('tuning:page', pk=draft.pk)


@login_required
@require_POST
def discard(request, pk):
    draft = get_object_or_404(Draft, pk=pk)
    try:
        drafts.discard(draft, supervisor.status())
    except drafts.TuneError as e:
        messages.error(request, str(e))
        return redirect('tuning:page', pk=draft.pk)
    messages.success(request, f'Draft "{draft.title()}" discarded.')
    return redirect('profiles:list')


@login_required
@require_POST
def try_again(request, pk):
    from oven_sessions.uploads import upload_waiting
    from .uploads import try_again as queue_again
    draft = get_object_or_404(Draft, pk=pk, upload_state=Draft.Upload.REFUSED)
    queue_again(draft)
    messages.info(request, upload_waiting(now_too=True).summary())
    return redirect('tuning:page', pk=draft.pk)
