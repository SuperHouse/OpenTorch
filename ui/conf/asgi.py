"""ASGI entry point, for the service on the oven: the operator view streams Server-Sent
Events from async views (see "Why Django" in replacement-plan.md).

On the Pi the UI runs under Daphne with DEBUG off, and no web server is in front of it. So
Django's static files handler serves static/ itself (from the app folders, no collectstatic,
because the root filesystem is read only). It is plenty for a kiosk and a few browsers.
Daphne's runserver on a Mac adds the same handler again around this one, which does no harm.

Every static file is sent with Cache-Control: no-cache, so the browser asks each time whether
its copy is still current (a short 304 when it is). Without it, Chromium kept using an old
operator.js after an update: the kiosk's cache from before the read-only root was turned on
is in the read-only layer, and comes back at every boot (2026-12-22)."""

import os

from django.contrib.staticfiles.handlers import ASGIStaticFilesHandler
from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'conf.settings')

class StaticFilesHandler(ASGIStaticFilesHandler):
    def serve(self, request):
        response = super().serve(request)
        response['Cache-Control'] = 'no-cache'
        return response


application = StaticFilesHandler(get_asgi_application())
