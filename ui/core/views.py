from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import views as auth_views
from django.shortcuts import redirect, render
from django.utils import timezone

from operator_view import supervisor

from .forms import DeviceSettingsForm
from .models import DeviceSettings


def masked_api_key(key):
    """The API key as the settings page shows it: only the last 4 characters."""
    if not key:
        return ''
    if len(key) <= 8:
        return '•' * len(key)
    return '•' * 8 + key[-4:]


class LoginView(auth_views.LoginView):
    """Django's login, plus the time when a session stops if nobody logs in. The login page
    does not count as an open UI (safety rule 11), so a session with nobody logged in stops
    after the supervisor's no-UI timeout."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        st = supervisor.status()
        if st and st.get('heating') and st.get('stops_in_s') is not None:
            context['session_stops_at'] = timezone.localtime() + timedelta(seconds=st['stops_in_s'])
            context['oven_state'] = st.get('state')
        return context


@staff_member_required
def device_settings_edit(request):
    """The oven's settings page. Every operator who logs in through Register is staff, so this
    is open to all operators until the tuning permission exists. Not while heating. Not yet:
    the Register state and sync, and the supervisor's limits (step 6)."""
    device_settings = DeviceSettings.get_solo()

    heating = supervisor.is_heating()
    if request.method == 'POST' and heating:
        messages.error(request, 'Not while heating. The settings were not changed.')
        return redirect('device_settings_edit')
    if request.method == 'POST':
        form = DeviceSettingsForm(request.POST, instance=device_settings)
        if form.is_valid():
            form.save()
            messages.success(request, 'Settings saved.')
            return redirect('device_settings_edit')
    else:
        form = DeviceSettingsForm(instance=device_settings)

    return render(request, 'core/device_settings_edit.html', {
        'form': form,
        'register_api_url': settings.REGISTER_API_URL,
        'register_api_key': masked_api_key(settings.REGISTER_API_KEY),
        'heating': heating,
    })
