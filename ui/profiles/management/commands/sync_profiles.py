from django.core.management.base import BaseCommand, CommandError

from profiles.sync import SyncError, sync_due, sync_profiles


class Command(BaseCommand):
    help = ('Get the paste profiles and oven settings from Register into the local cache. Run it '
            'at start-up, and from a timer with --if-due.')

    def add_arguments(self, parser):
        parser.add_argument(
            '--if-due', action='store_true',
            help='Sync only if the interval in the settings has passed since the last try. '
                 '"At start-up only" is never due.',
        )

    def handle(self, *args, **options):
        if options['if_due'] and not sync_due():
            self.stdout.write('Not due.')
            return
        try:
            result = sync_profiles()
        except SyncError as e:
            raise CommandError(str(e)) from e
        for line in result.skipped:
            self.stderr.write(self.style.WARNING(f'Skipped {line}'))
        self.stdout.write(self.style.SUCCESS(result.summary()))
