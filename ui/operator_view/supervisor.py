"""The UI's link to the supervisor (opentorchd), through controller/oven/client.py. The only
module of the UI that talks to it."""
from django.conf import settings

from oven.client import Client, ServiceError, ServiceLost, subscribe  # noqa: F401  (re-exported)

STATUS_TIMEOUT_S = 3        # status and heartbeat never wait for the bus
COMMAND_TIMEOUT_S = 60      # a start on a bad bus takes a while


def socket_path():
    return settings.OPENTORCH_SOCKET or None


def request(cmd, timeout=COMMAND_TIMEOUT_S, **fields):
    """Send one request. Returns the reply. ServiceError: refused. ServiceLost: no answer."""
    with Client(socket_path(), timeout=timeout) as client:
        return client.request(cmd, **fields)


def status():
    """The status now, or None when opentorchd does not answer."""
    try:
        return request('status', timeout=STATUS_TIMEOUT_S)['status']
    except (ServiceLost, ServiceError, OSError, ValueError):
        return None


def config():
    """The limits and settings opentorchd runs with (read only), or None when it does not
    answer."""
    try:
        return request('config', timeout=STATUS_TIMEOUT_S)['config']
    except (ServiceLost, ServiceError, OSError, ValueError, KeyError):
        return None


def history():
    """The zone and probe PVs of the last 30 minutes, in every state (see
    controller/oven/history.py), or None when opentorchd does not answer."""
    try:
        return request('history', timeout=STATUS_TIMEOUT_S)['history']
    except (ServiceLost, ServiceError, OSError, ValueError, KeyError):
        return None


def is_heating():
    """True while a session heats. False when opentorchd does not answer: then nothing can
    be heating under its control."""
    st = status()
    return bool(st and st.get('heating'))


def events():
    """Async generator of the supervisor's events, for the SSE relay."""
    return subscribe(socket_path())
