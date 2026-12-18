from django.contrib.staticfiles.management.commands.runserver import Command as StaticfilesRunserverCommand


class Command(StaticfilesRunserverCommand):
    # Register's dev server uses 8000 and testomatic-ui's uses 8001. Use 8002 here, so that
    # all three can run at once on one machine.
    default_port = '8002'
