"""Client of opentorchd's socket, for ovenctl and the UI. Standard library
only, and nothing from the bus or supervisor code. The protocol is described
in server.py."""

import asyncio
import json
import os
import socket
from pathlib import Path

MAX_EVENT = 1 << 20     # bytes in one line from opentorchd; a status is a few kB


def default_socket():
    """$OPENTORCH_SOCKET, else /run/opentorch (systemd, on the Pi), else the
    home folder (the Macs)."""
    if os.environ.get("OPENTORCH_SOCKET"):
        return Path(os.environ["OPENTORCH_SOCKET"])
    if Path("/run/opentorch").is_dir():
        return Path("/run/opentorch/supervisor.sock")
    return Path.home() / ".opentorch" / "supervisor.sock"


class ServiceError(Exception):
    """opentorchd refused the request."""


class ServiceLost(Exception):
    """opentorchd does not run, or stopped answering."""


class Client:
    """One connection. After subscribe(), use it only for events(): send
    requests on a second Client."""

    def __init__(self, path=None, timeout=60):
        path = path or default_socket()
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(timeout)      # a start on a bad bus takes a while
        try:
            self.sock.connect(str(path))
        except OSError as e:
            self.sock.close()
            raise ServiceLost(f"opentorchd does not answer on {path} ({e})") from None
        self.f = self.sock.makefile("rb")

    def close(self):
        self.f.close()
        self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _read(self):
        try:
            line = self.f.readline()
        except OSError as e:
            raise ServiceLost(f"opentorchd: {e}") from None
        if not line.endswith(b"\n"):
            raise ServiceLost("opentorchd closed the connection")
        return json.loads(line)

    def request(self, cmd, **fields):
        """Returns the reply; ServiceError if it was refused."""
        try:
            self.sock.sendall(json.dumps({"cmd": cmd, **fields}).encode() + b"\n")
        except OSError as e:
            raise ServiceLost(f"opentorchd: {e}") from None
        while "ok" not in (reply := self._read()):
            pass                            # an event in between
        if not reply["ok"]:
            raise ServiceError(reply["error"])
        return reply

    def status(self):
        return self.request("status")["status"]

    def subscribe(self):
        """Returns the status now; then read events()."""
        return self.request("subscribe")["status"]

    def events(self):
        while True:
            yield self._read()


async def subscribe(path=None):
    """Async generator for the UI's live relay (Server-Sent Events): first
    {"event": "status", "status": ...} with the status now, then every event
    as opentorchd sends it. Raises ServiceLost if opentorchd does not run or
    goes away. Closing the generator closes the connection."""
    path = path or default_socket()
    try:
        reader, writer = await asyncio.open_unix_connection(str(path), limit=MAX_EVENT)
    except OSError as e:
        raise ServiceLost(f"opentorchd does not answer on {path} ({e})") from None
    try:
        writer.write(json.dumps({"cmd": "subscribe"}).encode() + b"\n")
        await writer.drain()
        while True:
            try:
                line = await reader.readline()
            except (OSError, ValueError) as e:      # ValueError: a line over the limit
                raise ServiceLost(f"opentorchd: {e}") from None
            if not line.endswith(b"\n"):
                raise ServiceLost("opentorchd closed the connection")
            msg = json.loads(line)
            if "ok" in msg:
                if not msg["ok"]:
                    raise ServiceError(msg["error"])
                yield {"event": "status", "status": msg["status"]}
            else:
                yield msg
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
