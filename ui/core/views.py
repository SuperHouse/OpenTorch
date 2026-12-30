from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.contrib.auth import views as auth_views
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from operator_view import supervisor
from oven_sessions.uploads import waiting_count
from profiles.models import SyncState

from . import system

from .forms import DeviceSettingsForm, PriceFormSet
from .models import DeviceSettings, ElectricityPrice, UserPreference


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
        device_settings = DeviceSettings.get_solo()
        context['oven_state'] = st.get('state') if st else 'LOST'
        if st and st.get('heating') and st.get('stops_in_s') is not None:
            context['session_stops_at'] = timezone.localtime(
                timezone.now() + timedelta(seconds=st['stops_in_s']), device_settings.tzinfo())
        context['recent'] = recent_operators(device_settings.tzinfo())
        context['time_zone'] = device_settings.timezone
        return context


RECENT_DAYS = 30
RECENT_MAX = 6


def recent_operators(tz):
    """The people who logged in on this oven in the last 30 days, newest first, for the tiles
    of the login page: a tap fills in the email (replacement-plan.md, "Screens", Login)."""
    from django.contrib.auth import get_user_model
    from register_satellite.avatar import get_avatar_color, get_initials
    since = timezone.now() - timedelta(days=RECENT_DAYS)
    users = get_user_model().objects.filter(last_login__gte=since, is_active=True) \
        .exclude(email='').select_related('operator_profile').order_by('-last_login')[:RECENT_MAX]
    today = timezone.localtime(timezone.now(), tz).date()
    people = []
    for u in users:
        profile = getattr(u, 'operator_profile', None)
        name = (profile.full_name if profile else '') or u.get_full_name() or u.email
        last = timezone.localtime(u.last_login, tz)
        when = f'today {last:%H:%M}' if last.date() == today else f'{last.day} {last:%b}'
        people.append({'name': name, 'email': u.email, 'initials': get_initials(name, u.email),
                       'color': get_avatar_color(u.email), 'sub': f'Last here {when}'})
    return people


@login_required
@require_POST
def toggle_theme(request):
    """The dark-mode button: light to dark or back, for the operator who is logged in."""
    pref, _ = UserPreference.objects.get_or_create(user=request.user)
    pref.dark_mode = not pref.dark_mode
    pref.save()
    return JsonResponse({'ok': True, 'theme': 'dark' if pref.dark_mode else 'light'})


@staff_member_required
def device_settings_edit(request):
    """The oven's settings page. Every operator who logs in through Register is staff, so this
    is open to all operators until the tuning permission exists. Not while heating. The right
    column is read only: the Register connection, the supervisor's limits and the system."""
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

    cfg = supervisor.config()
    st = supervisor.status()
    log_count, free_bytes = system.log_facts()
    return render(request, 'core/device_settings_edit.html', {
        'form': form,
        'register_api_url': settings.REGISTER_API_URL,
        'register_api_key': masked_api_key(settings.REGISTER_API_KEY),
        'heating': heating,
        'prices': ElectricityPrice.objects.all(),
        'sync_state': SyncState.get_solo(),
        'uploads_waiting': waiting_count(),
        'config': cfg,
        'limits': system.limit_rows(cfg),
        'port_error': st.get('port_error') if st else None,
        'log_count': log_count,
        'free_gb': round(free_bytes / 1e9, 1) if free_bytes is not None else None,
        'wall_url': request.build_absolute_uri(reverse('wall')),
        'tz': device_settings.tzinfo(),
        'service_started': system.started(cfg),
    })


@staff_member_required
def electricity_prices(request):
    """The dated price list: correct, add or delete a price (issue #12). Not while heating, as
    the other settings."""
    device_settings = DeviceSettings.get_solo()
    heating = supervisor.is_heating()
    if request.method == 'POST' and heating:
        messages.error(request, 'Not while heating. The prices were not changed.')
        return redirect('electricity_prices')
    with timezone.override(device_settings.tzinfo()):       # the times in the form are the oven's
        formset = PriceFormSet(request.POST or None, queryset=ElectricityPrice.objects.all())
        if request.method == 'POST' and formset.is_valid():
            formset.save()
            messages.success(request, 'Prices saved.')
            return redirect('electricity_prices')
        return render(request, 'core/electricity_prices.html', {
            'formset': formset, 'heating': heating, 'time_zone': device_settings.timezone})
