"""ASGI entry point, for the service on the oven: the operator view will stream
Server-Sent Events from async views (see "Why Django" in replacement-plan.md)."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'conf.settings')

application = get_asgi_application()
