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
