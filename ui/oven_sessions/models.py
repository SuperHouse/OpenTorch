"""What the oven remembers about the upload of each session to Register. The sessions
themselves are the files of opentorchd (see records.py)."""
from django.db import models


class Upload(models.Model):
    """The upload of one session that has ended. Made by uploads.scan(), once for each
    session."""

    class State(models.TextChoices):
        WAITING = 'WAITING', 'Waiting'              # to be sent, or to be sent again
        UPLOADED = 'UPLOADED', 'Uploaded'
        REFUSED = 'REFUSED', 'Refused'              # 400 / 422: sending it again would not help
        LOCAL = 'LOCAL', 'Local only'               # not for Register, see `last_error`

    log_name = models.CharField(max_length=100, unique=True)
    session_uuid = models.UUIDField()
    state = models.CharField(max_length=10, choices=State.choices, default=State.WAITING)
    register_id = models.PositiveIntegerField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    # Why the last try failed, why Register refused it, or why it is local only.
    last_error = models.TextField(blank=True)
    last_attempt_dt = models.DateTimeField(null=True, blank=True)
    next_try_dt = models.DateTimeField(null=True, blank=True)       # null: as soon as possible
    uploaded_dt = models.DateTimeField(null=True, blank=True)
    created_dt = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-log_name']

    def __str__(self):
        return f'{self.log_name} ({self.get_state_display()})'


class ProbePass(models.Model):
    """What the operator did with a probe pass that passes.find() found in a session log:
    saved (to go to Register) or discarded. A pass that is in neither state is only in the
    log. Known by its log and its start (elapsed_s of the 40 °C rise, to 0.1 s)."""

    class State(models.TextChoices):
        SAVED = 'SAVED', 'Saved'
        DISCARDED = 'DISCARDED', 'Discarded'

    class Upload(models.TextChoices):
        NONE = '', 'Not saved'
        WAITING = 'WAITING', 'Waiting'          # goes with its session, or on its own after it
        UPLOADED = 'UPLOADED', 'Uploaded'
        REFUSED = 'REFUSED', 'Refused'
        LOCAL = 'LOCAL', 'Local only'           # its session is not for Register

    log_name = models.CharField(max_length=100)
    start_s = models.FloatField()
    end_s = models.FloatField()
    revision = models.PositiveIntegerField(null=True, blank=True)
    measures = models.JSONField(default=dict)   # Register's field names, see passes.REGISTER_FIELDS
    state = models.CharField(max_length=10, choices=State.choices)
    by = models.CharField(max_length=254, blank=True)
    changed_dt = models.DateTimeField(auto_now=True)
    upload_state = models.CharField(max_length=10, choices=Upload.choices, default=Upload.NONE, blank=True)
    register_id = models.PositiveIntegerField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    next_try_dt = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['log_name', 'start_s']
        constraints = [models.UniqueConstraint(fields=['log_name', 'start_s'], name='one_pass_per_start')]

    def __str__(self):
        return f'{self.log_name} pass at {self.start_s:.0f} s ({self.get_state_display()})'

    def register_data(self):
        """The pass as Register takes it, in a session upload or on its own."""
        return {'start_s': round(self.start_s, 1), 'end_s': round(self.end_s, 1),
                'revision': self.revision, **self.measures}
