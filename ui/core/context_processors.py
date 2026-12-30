from __VERSION import VERSION


def project_version(request):
    return {
        'VERSION': VERSION,
    }


def keyboard(request):
    """on_screen_keyboard: show the kiosk's own keyboard on this page (settings.OPENTORCH_KEYBOARD)."""
    from django.conf import settings
    mode = getattr(settings, 'OPENTORCH_KEYBOARD', 'kiosk')
    if mode == 'always':
        return {'on_screen_keyboard': True}
    if mode == 'never':
        return {'on_screen_keyboard': False}
    return {'on_screen_keyboard': request.META.get('REMOTE_ADDR') in ('127.0.0.1', '::1')}


def theme(request):
    """data-theme of <html>: the operator's dark mode. The wall display sets its own."""
    from .models import UserPreference
    return {'theme': UserPreference.theme(getattr(request, 'user', None))}


def op_bar(request):
    """The top bar of every logged-in page (core/partial-op-bar.html, issue #5): the Register
    state of the last profile sync, and op_bar_config for static/js/opbar.js."""
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return {}
    from django.urls import reverse

    from profiles.models import ChosenProfile, SyncState
    from .models import DeviceSettings
    sync_state = SyncState.get_solo()
    device_settings = DeviceSettings.get_solo()
    return {
        'register_ok': not sync_state.last_error,
        'register_error': sync_state.last_error,
        'op_bar_config': {
            'timeZone': device_settings.timezone,
            'power': {'zoneW': device_settings.zone_watt_map(), 'baseW': device_settings.base_load_w},
            'chosen': ChosenProfile.current() is not None,
            'urls': {'status': reverse('oven_status'), 'events': reverse('oven_events')},
        },
    }
