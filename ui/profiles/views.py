import zoneinfo

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.models import DeviceSettings

from .models import OvenInfo, SettingsVersion, SyncState
from .sync import SyncError, sync_profiles


@login_required
def profile_list(request):
    """The synced profiles on the left, the selected one (`?v=<pk>`) on the right. "Use this
    profile" and "Tune" come with the operator view and tuning."""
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
    }
    if selected:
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
    url = reverse('profiles:list')
    selected = request.POST.get('v', '')
    return redirect(f'{url}?v={selected}' if selected.isdigit() else url)


def _device_tz(device_settings):
    try:
        return zoneinfo.ZoneInfo(device_settings.timezone)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return zoneinfo.ZoneInfo('UTC')
