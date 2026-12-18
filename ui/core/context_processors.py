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
