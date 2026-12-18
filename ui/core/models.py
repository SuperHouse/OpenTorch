import zoneinfo

from django.db import models


def timezone_choices():
    """The IANA zone names installed on this machine, for the settings form. Not given as the
    model field's `choices`: the list differs between machines (a Mac and the Pi), and in the
    model it would go into the migrations. The same as in testomatic-ui."""
    return [(name, name) for name in sorted(zoneinfo.available_timezones())]


class DeviceSettings(models.Model):
    """The oven's own settings that the settings page can change. One row (`get_solo()`), as
    testomatic-ui's DeviceSettings.

    Not here: the Register URL and API key (in ui/.env, shown read only), and the settings
    that the supervisor needs to run safely (serial port, SV cap, cool-down, heartbeat
    timeout), which are in the supervisor's own configuration. See "What to take from
    Testomatic" and "Screens" (Settings) in replacement-plan.md."""

    class SyncInterval(models.TextChoices):
        EVERY_15_MINUTES = '15m', 'Every 15 minutes'
        EVERY_HOUR = '1h', 'Every hour'
        STARTUP_ONLY = 'startup', 'At start-up only'

    profile_sync_interval = models.CharField(
        max_length=10, choices=SyncInterval.choices, default=SyncInterval.EVERY_15_MINUTES,
        help_text='How often the oven gets the paste profiles and oven settings from Register.',
    )
    belt_mm_per_min_per_hz = models.DecimalField(
        'Belt speed at 1 Hz (mm/min)',
        max_digits=7, decimal_places=2, null=True, blank=True,
        help_text='Measure it: time a mark on the belt over a measured distance at a known '
                  'frequency, and divide the speed by the frequency. Leave blank until it is '
                  'measured: until then the screens show the belt speed in Hz only.',
    )
    timezone = models.CharField(
        max_length=63, default='Australia/Melbourne',
        help_text="The oven's local time zone, for the clock and the times on the screens.",
    )
    ready_chime = models.BooleanField(
        'Chime when the oven is READY', default=True,
        help_text='Every zone is within its band of its SV for 3 minutes.',
    )
    fault_chime = models.BooleanField('Chime on a fault', default=True)

    class Meta:
        verbose_name = 'Device settings'
        verbose_name_plural = 'Device settings'

    def __str__(self):
        return 'Device settings'

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def tzinfo(self):
        """The time zone to show times in. UTC if the name is not known."""
        try:
            return zoneinfo.ZoneInfo(self.timezone)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            return zoneinfo.ZoneInfo('UTC')


class UserPreference(models.Model):
    """One operator's own choices on this oven (the user is the local copy of the Register
    user, so the choice follows the operator). Dark mode is the top bar's button, not a
    setting (replacement-plan.md, "Screens")."""
    user = models.OneToOneField('auth.User', on_delete=models.CASCADE, related_name='preference')
    dark_mode = models.BooleanField(default=False)

    def __str__(self):
        return f'Preferences of {self.user}'

    @classmethod
    def theme(cls, user):
        """'dark' or 'light' for a user (light when not logged in)."""
        if not getattr(user, 'is_authenticated', False):
            return 'light'
        pref = cls.objects.filter(user=user).first()
        return 'dark' if pref and pref.dark_mode else 'light'
