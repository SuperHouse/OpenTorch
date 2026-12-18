"""Tuning on the oven (replacement-plan.md, "Tuning on the oven"): a draft is a copy of a
settings version that can be changed and run on the oven. Each set of changes is a numbered
revision. "Save as version" sends the draft to Register as the next version of its set (or, on a
conflict, as a new set). Drafts are kept on the oven only, in this database (decided
2026-12-18), and anyone who can log in may tune."""
from django.db import models

from profiles.models import PasteProfile, SettingsVersion


class Draft(models.Model):
    class State(models.TextChoices):
        OPEN = 'OPEN', 'Open'           # can be changed and run
        SAVED = 'SAVED', 'Saved'        # sent, or waiting to be sent, to Register; no more changes
        DISCARDED = 'DISCARDED', 'Discarded'

    class Upload(models.TextChoices):
        NONE = '', 'Not saved'
        WAITING = 'WAITING', 'Waiting'
        UPLOADED = 'UPLOADED', 'Uploaded'
        REFUSED = 'REFUSED', 'Refused'

    profile = models.ForeignKey(PasteProfile, on_delete=models.PROTECT, related_name='drafts')
    name = models.CharField(max_length=100)         # the name of the set of settings
    # The version that the draft was made from. Its set gets the next version when it is saved.
    based_on = models.ForeignKey(SettingsVersion, on_delete=models.PROTECT, null=True, blank=True,
                                 related_name='drafts')
    # The latest revision's values, the same as revisions.last()
    zone_svs = models.JSONField()
    belt_hz = models.DecimalField(max_digits=5, decimal_places=2)
    revision = models.PositiveIntegerField(default=1)
    state = models.CharField(max_length=10, choices=State.choices, default=State.OPEN)
    created_by = models.CharField(max_length=254, blank=True)
    created_dt = models.DateTimeField(auto_now_add=True)
    changed_dt = models.DateTimeField(auto_now=True)

    # Save as version, and the upload to Register (POST reflow/settings/)
    notes = models.TextField(blank=True)
    saved_by = models.CharField(max_length=254, blank=True)
    saved_dt = models.DateTimeField(null=True, blank=True)
    upload_state = models.CharField(max_length=10, choices=Upload.choices, default=Upload.NONE, blank=True)
    # Set when the draft goes to Register as a new set: after a conflict (409), or when its set
    # is gone (404).
    new_set_name = models.CharField(max_length=100, blank=True)
    set_gone = models.BooleanField(default=False)       # 404: send it without based_on_id
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    last_attempt_dt = models.DateTimeField(null=True, blank=True)
    next_try_dt = models.DateTimeField(null=True, blank=True)
    # The version that Register made from it
    saved_version = models.ForeignKey(SettingsVersion, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+')

    class Meta:
        ordering = ['-changed_dt']

    def __str__(self):
        return self.title()

    def title(self):
        if self.based_on:
            return f'{self.name}, draft from v{self.based_on.version}'
        return f'{self.name}, new draft'

    def sv_range(self):
        on = [sv for sv in self.zone_svs if sv]
        if not on:
            return 'All zones off'
        low, high = min(on), max(on)
        return f'{low} °C' if low == high else f'{low}–{high} °C'

    @property
    def source(self):
        """The `source` of the profile that the supervisor runs: how a session, its record and
        the status name this draft."""
        return f'draft:{self.pk}'


class Revision(models.Model):
    """One set of changes to a draft. Revision 1 is the copy of the version it was made from."""

    draft = models.ForeignKey(Draft, on_delete=models.CASCADE, related_name='revisions')
    number = models.PositiveIntegerField()
    zone_svs = models.JSONField()
    belt_hz = models.DecimalField(max_digits=5, decimal_places=2)
    changes = models.CharField(max_length=500, blank=True)      # e.g. "Z11 255→260, belt 5.80→5.90 Hz"
    made_by = models.CharField(max_length=254, blank=True)
    made_dt = models.DateTimeField(auto_now_add=True)
    # The session it was applied to while the oven was hot, or '' if made while not heating.
    session_log = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ['draft', 'number']
        constraints = [models.UniqueConstraint(fields=['draft', 'number'], name='unique_revision_number')]

    def __str__(self):
        return f'{self.draft.name} rev {self.number}'
