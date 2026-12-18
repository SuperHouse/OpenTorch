from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from .forms import DeviceSettingsForm
from .models import DeviceSettings


def masked_api_key(key):
    """The API key as the settings page shows it: only the last 4 characters."""
    if not key:
        return ''
    if len(key) <= 8:
        return '•' * len(key)
    return '•' * 8 + key[-4:]


@login_required
def home(request):
    """Placeholder for the operator view (Phase 4, step 3)."""
    return render(request, 'core/home.html')


@staff_member_required
def device_settings_edit(request):
    """The oven's settings page. Every operator who logs in through Register is staff, so this
    is open to all operators until the tuning permission exists. Not yet: "not while heating",
    the Register state and sync, and the supervisor's limits (they need the socket client)."""
    device_settings = DeviceSettings.get_solo()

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
    })
