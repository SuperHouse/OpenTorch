
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.models import DeviceSettings

from operator_view import supervisor
from tuning.models import Draft

from .models import ChosenProfile, OvenInfo, SettingsVersion, SyncState
from .sync import SyncError, sync_profiles


@login_required
def profile_list(request):
    """The synced profiles on the left, the selected one (`?v=<pk>`) on the right. The drafts that are
    open, or saved and not yet in Register, are listed under the profiles."""
    versions = list(SettingsVersion.objects.filter(listed=True).select_related('profile'))
    selected = None
    wanted = request.GET.get('v', '')
    if wanted.isdigit():
        selected = next((v for v in versions if v.pk == int(wanted)), None)
    if selected is None and versions:
        selected = versions[0]

    device_settings = DeviceSettings.get_solo()
    oven = OvenInfo.current()
    context = {
        'versions': versions,
        'selected': selected,
        'oven': oven,
        'sync_state': SyncState.get_solo(),
        'device_tz': _device_tz(device_settings),
        'chosen': ChosenProfile.current(),
        'heating': supervisor.is_heating(),
        'drafts': list(Draft.objects.exclude(state=Draft.State.DISCARDED)
                       .exclude(upload_state=Draft.Upload.UPLOADED).select_related('profile')),
    }
    if selected:
        context['open_draft'] = next((d for d in context['drafts']
                                      if d.based_on_id == selected.pk and d.state == Draft.State.OPEN), None)
        profile = selected.profile
        context['points'] = profile.labelled_points()
        context['chart_data'] = {
            'points': [{'x': p['time_s'], 'y': p['temp_c'], 'label': p['label']} for p in context['points']],
            'liquidus': profile.liquidus_c,
        }
        if oven and len(selected.zone_svs) == oven.zone_count:
            context['grid'] = oven.zone_grid(selected.zone_svs)
        calibration = device_settings.belt_mm_per_min_per_hz
        if calibration:
            context['belt_mm_per_min'] = round(selected.belt_hz * calibration)
    return render(request, 'profiles/profile_list.html', context)


@login_required
@require_POST
def profile_sync(request):
    """The "Update now" button."""
    try:
        result = sync_profiles()
    except SyncError as e:
        messages.error(request, f'{e} The oven keeps the profiles it has.')
    else:
        if result.skipped:
            messages.warning(request, result.summary())
        else:
            messages.success(request, result.summary())
    if request.POST.get('back') == 'settings':
        return redirect('device_settings_edit')
    url = reverse('profiles:list')
    selected = request.POST.get('v', '')
    return redirect(f'{url}?v={selected}' if selected.isdigit() else url)


@login_required
@require_POST
def profile_use(request, pk):
    """"Use this profile": the version that Start heating runs. Not while heating: the session
    keeps the settings it started with."""
    version = get_object_or_404(SettingsVersion, pk=pk, listed=True)
    if supervisor.is_heating():
        messages.error(request, 'Not while heating. Stop the session first, or wait until it ends.')
        return redirect(f"{reverse('profiles:list')}?v={pk}")
    chosen = ChosenProfile.get_solo()
    chosen.version = version
    chosen.chosen_by = request.user.email or request.user.get_username()
    chosen.chosen_dt = timezone.now()
    chosen.save()
    messages.success(request, f'{version.profile.name}, {version.name} v{version.version} is the profile for the next session.')
    return redirect('home')


def _device_tz(device_settings):
    return device_settings.tzinfo()
