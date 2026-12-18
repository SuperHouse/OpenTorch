from django.core.management.base import BaseCommand

from oven_sessions.uploads import upload_waiting


class Command(BaseCommand):
    help = ('Upload the sessions that have ended to Register. Run it from a timer, every '
            'minute: a session that failed waits 1, 2, 5, 10, 30 and then 60 minutes between tries.')

    def add_arguments(self, parser):
        parser.add_argument('--now', action='store_true',
                            help='Try every waiting session now, also those still waiting for their next try.')

    def handle(self, *args, **options):
        result = upload_waiting(now_too=options['now'])
        for upload in result.refused:
            self.stderr.write(self.style.WARNING(f'{upload.log_name}: {upload.last_error}'))
        style = self.style.WARNING if result.failed or result.refused else self.style.SUCCESS
        self.stdout.write(style(result.summary()))
