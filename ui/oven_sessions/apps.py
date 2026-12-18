from django.apps import AppConfig


class OvenSessionsConfig(AppConfig):
    # Not "sessions": that is the label of django.contrib.sessions.
    name = 'oven_sessions'
    verbose_name = 'Sessions'
