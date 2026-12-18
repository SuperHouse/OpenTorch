from daphne.management.commands.runserver import Command as DaphneRunserverCommand


class Command(DaphneRunserverCommand):
    """The dev server is ASGI (Daphne), as on the oven: the operator view streams Server-Sent
    Events from an async view, which a WSGI server cannot do. Daphne's runserver also serves
    the static files.

    Register's dev server uses 8000 and testomatic-ui's uses 8001. Use 8002 here, so that all
    three can run at once on one machine."""
    default_port = '8002'
