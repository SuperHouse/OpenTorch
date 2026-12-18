"""The local cache of what the oven gets from Register (`GET reflow/oven/` and
`GET reflow/settings/`, see register/API.md, "Reflow Oven Endpoints"). The oven runs from this
cache, so it works when Register cannot be reached. Nothing here is ever deleted by a sync."""
from django.db import models

PHASES = ['START', 'HEAT', 'SOAK', 'SPIKE', 'COOL']
PHASE_LABELS = {'START': 'Start', 'HEAT': 'Heat', 'SOAK': 'Soak', 'SPIKE': 'Spike', 'COOL': 'Cool'}


class OvenInfo(models.Model):
    """This oven as Register knows it, with the zones and limits of its type. One row."""

    register_id = models.PositiveIntegerField()
    name = models.CharField(max_length=100)
    oven_type_id = models.PositiveIntegerField()
    oven_type_name = models.CharField(max_length=100)
    zone_count = models.PositiveSmallIntegerField()
    # One entry per zone: {"zone": 1, "label": "T1", "row": "top"/"bottom", "column": 1, "span": 1}
    zone_layout = models.JSONField()
    sv_max = models.PositiveSmallIntegerField()
    belt_hz_min = models.DecimalField(max_digits=5, decimal_places=2)
    belt_hz_max = models.DecimalField(max_digits=5, decimal_places=2)
    synced_dt = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Oven'
        verbose_name_plural = 'Oven'

    def __str__(self):
        return f'{self.name} ({self.oven_type_name})'

    @classmethod
    def current(cls):
        """The oven, or None before the first sync."""
        return cls.objects.filter(pk=1).first()

    def zone_grid(self, values):
        """The zones for profiles/partial-zones.html: each with its place in a CSS grid (top
        row 1, bottom row 3, the belt between them) and its entry of `values` (zone 1 first).
        The same as Register's OvenType.zone_grid()."""
        return {
            'columns': max(z['column'] + z['span'] - 1 for z in self.zone_layout),
            'cells': [{'zone': z['zone'], 'label': z['label'], 'value': values[z['zone'] - 1],
                       'row': 1 if z['row'] == 'top' else 3, 'column': z['column'], 'span': z['span']}
                      for z in sorted(self.zone_layout, key=lambda z: (z['row'] != 'top', z['column']))],
        }


class PasteProfile(models.Model):
    """A paste profile from Register: the paste and its target curve. It has no versions in
    Register, so a sync changes it to the values that Register has now."""

    register_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=100)
    paste = models.CharField(max_length=100, blank=True)
    alloy = models.CharField(max_length=50, blank=True)
    liquidus_c = models.PositiveSmallIntegerField()
    notes = models.TextField(blank=True)
    # Five points in the order of PHASES: {"phase": "HEAT", "time_s": 90, "temp_c": 150}.
    # Each point is the end of its phase; START is at 0 s.
    points = models.JSONField()
    synced_dt = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    def labelled_points(self):
        return [dict(p, label=PHASE_LABELS[p['phase']], n=i) for i, p in enumerate(self.points)]

    def sparkline_card(self):
        return self.sparkline(width=340, height=64, pad=4)

    def sparkline_small(self):
        return self.sparkline(width=72, height=32)

    def sparkline(self, width=96, height=32, pad=2):
        """The target curve as SVG polyline points, for the small curve in the list. Time on x,
        temperature from 0 °C on y. Also the y of the liquidus line."""
        t_max = max(p['time_s'] for p in self.points) or 1
        c_max = max([p['temp_c'] for p in self.points] + [self.liquidus_c]) or 1

        def x(t):
            return round(pad + (width - 2 * pad) * t / t_max, 1)

        def y(c):
            return round(height - pad - (height - 2 * pad) * c / c_max, 1)

        return {
            'points': ' '.join(f"{x(p['time_s'])},{y(p['temp_c'])}" for p in self.points),
            'liquidus_y': y(self.liquidus_c),
            'width': width,
            'height': height,
        }


class SettingsVersion(models.Model):
    """One SAVED version of a named set of oven settings. Register never changes a SAVED
    version, so a sync only adds these; it changes only `listed`.

    `listed` is True while the version is in Register's settings list, which has the latest
    SAVED version of each set. An older version, or a version of a set that was deleted in
    Register, stays here (sessions can name it) but is not listed."""

    class Source(models.TextChoices):
        REGISTER = 'REGISTER', 'Register'
        OVEN = 'OVEN', 'Oven'

    register_id = models.PositiveIntegerField(unique=True)
    settings_id = models.PositiveIntegerField()
    name = models.CharField(max_length=100)
    oven_type_id = models.PositiveIntegerField()
    version = models.PositiveIntegerField()
    created_dt = models.DateTimeField()
    notes = models.TextField(blank=True)
    source = models.CharField(max_length=10, choices=Source.choices)
    created_by = models.CharField(max_length=200, blank=True)
    operator_email = models.CharField(max_length=254, blank=True)
    based_on_id = models.PositiveIntegerField(null=True, blank=True)
    zone_svs = models.JSONField()   # one SV (°C) per zone, zone 1 first; 0 = zone off
    belt_hz = models.DecimalField(max_digits=5, decimal_places=2)
    profile = models.ForeignKey(PasteProfile, on_delete=models.PROTECT, related_name='settings_versions')
    listed = models.BooleanField(default=True)
    first_synced_dt = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['profile__name', 'name', '-version']

    def __str__(self):
        return f'{self.name} v{self.version}'

    def sv_range(self):
        """The lowest and highest SV of the zones that are on, as text."""
        on = [sv for sv in self.zone_svs if sv]
        if not on:
            return 'All zones off'
        low, high = min(on), max(on)
        return f'{low} °C' if low == high else f'{low}–{high} °C'


class SyncState(models.Model):
    """When the last sync was tried and when it last worked. One row."""

    last_attempt_dt = models.DateTimeField(null=True, blank=True)
    last_success_dt = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)       # empty when the last sync worked
    last_warnings = models.TextField(blank=True)    # versions skipped by the last sync, one per line

    class Meta:
        verbose_name = 'Sync state'
        verbose_name_plural = 'Sync state'

    def __str__(self):
        return 'Sync state'

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def warnings(self):
        return [line for line in self.last_warnings.splitlines() if line]


class ChosenProfile(models.Model):
    """The settings version that "Start heating" runs: one for the oven, the same on the kiosk
    and on every browser on the LAN. One row. Chosen with "Use this profile"."""

    version = models.ForeignKey(SettingsVersion, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    chosen_by = models.CharField(max_length=254, blank=True)
    chosen_dt = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Chosen profile'
        verbose_name_plural = 'Chosen profile'

    def __str__(self):
        return str(self.version) if self.version else 'None'

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @classmethod
    def current(cls):
        """The chosen version, or None. A version that Register no longer lists is not offered."""
        version = cls.get_solo().version
        return version if version and version.listed else None
