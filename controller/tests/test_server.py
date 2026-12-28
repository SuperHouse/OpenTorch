import json
import os
import shutil
import stat
import tempfile
import threading
import time
import unittest
from unittest import mock
from datetime import datetime
from pathlib import Path

import opentorchd
from oven import protocol as pr
from oven.bus import Bus, PortLost
import asyncio

from oven.client import Client, ServiceError, ServiceLost, subscribe
from oven.sessionlog import Log
from oven.server import Service, SocketServer
from oven.supervisor import Limits, Refused, State, Supervisor

from .fake_oven import simulated_oven
from .test_phase1 import quiet
from .test_supervisor import heat_ons, make

COLD = [0] * 12


def profile(belt_hz=5, **svs):
    """profile(z3=60) -> settings with only zone 3 heating."""
    sv = [svs.get(f"z{n}", 0) for n in range(1, 13)]
    return {"name": "test", "setpoints": sv, "belt_hz": belt_hz}


class ServiceCase(unittest.TestCase):
    def start_service(self, prepare=None, limits=None, **kw):
        # a short path: macOS allows about 100 characters for a socket
        self.dir = Path(tempfile.mkdtemp(prefix="ot", dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.sup, self.oven = make(limits=limits, sensors=True, vfd_every=1)
        if prepare:
            prepare(self.oven)
        self.printed = []
        kw.setdefault("period", 0.02)
        self.service = Service(self.sup, self.dir / "logs", out=self.printed.append, **kw)
        self.path = self.dir / "s.sock"
        self.server = SocketServer(self.service, self.path)
        self.thread = threading.Thread(target=self.service.serve, daemon=True)
        self.thread.start()
        self.addCleanup(self.end_service)
        self.client = self.connect()
        self.wait(lambda st: any(st["zones"].values()) or st["state"] == "OFF")

    def end_service(self):
        self.service.shut_down()
        self.thread.join(20)
        self.server.close()
        self.assertFalse(self.thread.is_alive())

    def connect(self):
        c = Client(self.path, timeout=20)
        self.addCleanup(c.close)
        return c

    def wait(self, cond, timeout=15):
        end = time.monotonic() + timeout
        while not cond(st := self.client.status()):
            self.assertLess(time.monotonic(), end, st)
            time.sleep(0.01)
        return st

    def assert_all_off(self):
        for addr in pr.ZONE_ADDRS:
            self.assertEqual(self.oven.cards[addr][pr.CMD], pr.CMD_HEAT_OFF, pr.device_name(addr))
        self.assertEqual(self.oven.cards[51][pr.AL2], 0)


class TestService(ServiceCase):
    def test_async_subscribe(self):
        self.start_service()

        async def first_events():
            got = []
            events = subscribe(self.path)
            async for msg in events:
                got.append(msg)
                if len(got) == 3:
                    break
            await events.aclose()
            return got
        got = asyncio.run(first_events())
        self.assertEqual(got[0]["event"], "status")
        self.assertEqual(got[0]["status"]["state"], "IDLE")
        self.assertEqual({m["event"] for m in got[1:]}, {"poll"})

    def test_async_subscribe_without_service(self):
        async def connect():
            async for _ in subscribe("/tmp/no-such-opentorch.sock"):
                pass
        with self.assertRaises(ServiceLost):
            asyncio.run(connect())

    def test_session_stop_and_log(self):
        self.start_service(limits=Limits(belt_cool_pv=25))
        st = self.client.request("start", profile=profile(z3=40), user="jon")["status"]
        self.assertEqual(st["state"], "HEATING")
        self.assertEqual(st["profile"]["setpoints"][2], 40)
        self.assertEqual(st["session"]["user"], "jon")
        self.wait(lambda s: s["zones"]["Z3"]["pv"] >= 35)
        st = self.connect().request("stop", user="tom")["status"]       # another client
        self.assertEqual(st["state"], "COOLING")
        self.assert_all_off()
        self.assertEqual(st["session"]["end_reason"], "stopped")
        st = self.wait(lambda s: s["state"] == "IDLE")
        self.assertEqual(st["belt"]["state"], "stopped")
        self.wait(lambda s: not s["logging"])
        self.assertEqual(heat_ons(self.oven), [51, 53])
        text = (self.dir / "logs" / st["session"]["log"]).read_text()
        for part in ("start requested by jon from CLI", "HEAT ON", "stop by tom",
                     "CONVEYOR STOP", "COOLING -> IDLE"):
            self.assertIn(part, text)

    def record(self, st):
        return json.loads((self.dir / "logs" / st["session"]["log"]).with_suffix(".json")
                          .read_text())

    def test_config(self):
        self.start_service(ui_timeout=0.6)
        cfg = self.client.request("config")["config"]
        self.assertEqual(cfg["limits"]["max_sv"], self.sup.limits.max_sv)
        self.assertEqual(cfg["limits"]["belt_cool_pv"], self.sup.limits.belt_cool_pv)
        self.assertEqual(cfg["ui_timeout_s"], 0.6)
        self.assertEqual(cfg["log_dir"], str(self.dir / "logs"))
        self.assertTrue(cfg["started"])

    def test_history_in_every_state(self):
        """Issue #7: the chart's readings come from opentorchd in IDLE and OFF
        too; no reply is a gap (None), and so is an open probe."""
        self.start_service()
        self.wait(lambda st: len(self.client.request("history")["history"]["times"]) >= 3)
        h = self.client.request("history")["history"]
        self.assertEqual(h["window_s"], 30 * 60)
        self.assertEqual(len(h["series"]), 16)
        for name, pvs in h["series"].items():
            self.assertEqual(len(pvs), len(h["times"]), name)
        self.assertEqual(h["series"]["Z1"][-1], 20)
        self.oven.silent.update(pr.ZONE_ADDRS + pr.SENSOR_ADDRS)
        self.oven.vfd_silent = True
        self.wait(lambda st: st["state"] == "OFF")
        n = len(self.client.request("history")["history"]["times"])
        self.wait(lambda st: len(self.client.request("history")["history"]["times"]) > n + 1)
        h = self.client.request("history")["history"]
        self.assertIsNone(h["series"]["Z1"][-1])
        self.assertEqual(h["times"], sorted(h["times"]))

    def test_history_error_is_not_a_fault(self):
        self.start_service()
        def broken(readings):
            raise RuntimeError("chart bug")
        real = self.service.history.add
        with mock.patch("oven.server.traceback.print_exc") as printed:
            self.service.history.add = broken
            self.client.request("start", profile=profile(z3=60))
            time.sleep(0.3)
            st = self.client.status()
            self.service.history.add = real
            time.sleep(0.1)
        self.assertTrue(printed.called)
        self.assertEqual(st["state"], "HEATING")
        self.assertIsNone(st["fault"])

    def test_session_record(self):
        self.start_service(limits=Limits(belt_cool_pv=25))
        st = self.client.request("start", profile=profile(z3=40), user="jon",
                                 **{"from": "KIOSK"})["status"]
        self.assertEqual(st["session"]["from"], "KIOSK")
        self.assertIsNotNone(st["session"]["started"])
        rec = self.record(st)
        self.assertEqual(rec["uuid"], st["session"]["uuid"])
        self.assertEqual((rec["format"], rec["log"], rec["user"], rec["from"]),
                         (1, st["session"]["log"], "jon", "KIOSK"))
        self.assertEqual(rec["profile"], st["profile"])
        self.assertGreaterEqual(rec["heat_on_s"], 0)
        self.assertIsNotNone(datetime.fromisoformat(rec["heat_on"]).utcoffset())
        self.assertIsNone(rec["heat_off_s"])
        self.assertFalse(rec["log_closed"])
        self.client.request("stop", user="tom")
        rec = self.record(st)
        self.assertEqual((rec["end_reason"], rec["end_text"]), ("stopped", "stop by tom"))
        self.assertGreaterEqual(rec["heat_off_s"], rec["heat_on_s"])
        self.assertFalse(rec["log_closed"])                 # the cool-down is still logged
        self.wait(lambda s: not s["logging"])
        rec = self.record(st)
        self.assertTrue(rec["log_closed"])
        # the elapsed times are those of the log rows
        rows = (self.dir / "logs" / rec["log"]).read_text().splitlines()
        heat_on = next(r for r in rows if ",HEAT ON" in r or '"HEAT ON' in r)
        self.assertAlmostEqual(float(heat_on.split(",")[1]), rec["heat_on_s"], delta=0.5)
        # a new session has a new uuid; an unknown "from" is CLI
        st2 = self.client.request("start", profile=profile(z3=40), **{"from": "x"})["status"]
        self.assertNotEqual(st2["session"]["uuid"], rec["uuid"])
        self.assertEqual(self.record(st2)["from"], "CLI")
        self.client.request("stop")

    def test_simulated_oven_marks_the_record(self):
        from oven.server import SIMULATED
        self.start_service()
        st = self.client.request("start", profile=profile(z3=40))["status"]
        self.assertFalse(self.record(st)["simulated"])
        self.client.request("stop")
        self.sup.bus.port_name = SIMULATED                  # as opentorchd.py --fake
        st = self.client.request("start", profile=profile(z3=40))["status"]
        self.assertTrue(self.record(st)["simulated"])
        self.client.request("stop")

    def test_refused_start_keeps_the_last_session(self):
        self.start_service()
        st = self.client.request("start", profile=profile(z3=40))["status"]
        with self.assertRaises(ServiceError):
            self.client.request("start", profile=profile(z3=50))      # already heating
        after = self.client.status()
        self.assertEqual(after["session"]["uuid"], st["session"]["uuid"])
        self.assertEqual(after["profile"]["setpoints"][2], 40)
        self.client.request("stop")
        self.wait(lambda s: s["state"] in ("COOLING", "IDLE"))
        files = sorted(p.name for p in (self.dir / "logs").iterdir())
        self.assertEqual(files, [st["session"]["log"], Path(st["session"]["log"]).with_suffix(".json").name])

    def test_refusals(self):
        self.start_service()
        for bad, why in [(None, "object"), ({"setpoints": [60]}, "12"),
                         ({"setpoints": COLD[1:] + [60.5]}, "whole"),
                         ({"setpoints": COLD[1:] + [True]}, "whole"),
                         (profile(z3=300), "outside"), (profile(z3=60, belt_hz=99), "outside"),
                         (profile(z3=60, belt_hz="5"), "number"),
                         (profile(z3=60, belt_hz=float("nan")), "outside"),
                         (profile(z3=200, belt_hz=None), "conveyor"), (profile(), "no zones")]:
            with self.subTest(bad), self.assertRaisesRegex(ServiceError, why):
                self.client.request("start", profile=bad)
        with self.assertRaisesRegex(ServiceError, "no fault"):
            self.client.request("reset")
        with self.assertRaisesRegex(ServiceError, "unknown command"):
            self.client.request("heat")
        self.assertEqual(heat_ons(self.oven), [])
        self.assertEqual(list((self.dir / "logs").glob("*")), [])       # no empty logs
        self.client.request("start", profile=profile(z3=60))
        with self.assertRaisesRegex(ServiceError, "HEATING|heating"):
            self.client.request("start", profile=profile(z3=60))

    def test_bad_lines_do_not_hurt(self):
        self.start_service()
        c = self.connect()
        for line in (b"nonsense\n", b"[1]\n", b"\xff\xfe\n", b'{"cmd": ["stop"]}\n'):
            c.sock.sendall(line)
            self.assertFalse(c._read()["ok"], line)
        try:
            c.sock.sendall(b"x" * 200000 + b"\n")
        except OSError:
            pass                                             # it hung up: also fine
        c = self.connect()
        c.sock.sendall(b'{"cmd": "status", "id": 7}\n')
        self.assertEqual(c._read()["id"], 7)

    def test_socket_is_not_for_everyone(self):
        self.start_service()
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o660)

    def test_second_service_refused_and_stale_socket_replaced(self):
        self.start_service()
        with self.assertRaisesRegex(OSError, "already running"):
            SocketServer(self.service, self.path)
        self.client.status()                                 # the first one still serves
        stale = self.dir / "old.sock"
        import socket
        with socket.socket(socket.AF_UNIX) as s:
            s.bind(str(stale))
        server = SocketServer(Service(self.sup, self.dir), stale)
        server.close()

    def test_events(self):
        self.start_service()
        c = self.connect()
        self.assertEqual(c.subscribe()["state"], "IDLE")
        self.client.request("start", profile=profile(z3=40))
        seen = {}
        for e in c.events():
            seen.setdefault(e["event"], e)
            if len(seen) == 3 and e["event"] == "poll" and e["status"]["heating"]:
                break
        self.assertEqual((seen["state"]["old"], seen["state"]["new"]), ("IDLE", "HEATING"))

    def test_slow_subscriber_is_dropped(self):
        self.start_service()
        c = self.connect()
        c.subscribe()
        for _ in range(40):
            self.service.publish({"event": "log", "text": "x" * 100000})
        self.wait(lambda s: not self.server.subscribers)

    # --- safety

    def test_no_ui_stops_the_session(self):
        self.start_service(ui_timeout=0.6)
        self.client.request("start", profile=profile(z3=60))
        end = time.monotonic() + 1.2
        while time.monotonic() < end:                        # watched: it goes on
            self.client.request("heartbeat", client="page-1")
            time.sleep(0.05)
        st = self.client.status()
        self.assertTrue(st["heating"])
        self.assertEqual(st["clients"], 1)
        st = self.wait(lambda s: not s["heating"], 5)        # status alone does not count
        self.assertEqual(st["session"]["end_reason"], "no UI")
        self.assertEqual(self.record(st)["end_reason"], "no UI")
        self.assertIsNone(st["fault"])
        self.assert_all_off()
        self.client.request("heartbeat", client="page-1")    # a UI comes back: stays off
        time.sleep(0.3)
        self.assertFalse(self.client.status()["heating"])

    def test_stop_does_not_wait_for_the_poll_round(self):
        self.start_service()
        self.client.request("start", profile=profile(z3=60))
        self.sup.bus.gap = 0.1                               # a round takes about 1.7 s
        c = self.connect()
        c.subscribe()
        next(e for e in c.events() if e["event"] == "poll")
        time.sleep(0.2)                                      # in the middle of a round
        n = len(self.oven.writes)
        self.client.request("stop")
        frames = [f for _, f in self.oven.writes[n:]]
        off = frames.index(pr.write_request(51, pr.CMD, pr.CMD_HEAT_OFF))
        self.assertLessEqual(off, 2)

    def test_stop_cancels_a_start_still_waiting(self):
        sup, oven = make()
        service = Service(sup, "/nonexistent", out=quiet)
        sup.step()
        start = service.submit("start", {"profile": profile(z3=60)})
        stop = service.submit("stop", {})
        service._handle_requests(0)
        self.assertIn("stop was sent after", start.result(0)["error"])
        self.assertTrue(stop.result(0)["ok"])
        self.assertEqual(heat_ons(oven), [])

    def test_start_after_a_stop_is_a_new_decision(self):
        self.start_service()
        self.client.request("start", profile=profile(z3=60))
        stop = self.service.submit("stop", {})
        start = self.service.submit("start", {"profile": profile(z4=60)})
        self.assertTrue(stop.result(10)["ok"])
        self.assertTrue(start.result(10)["ok"])
        self.assertEqual(len(list((self.dir / "logs").glob("*.csv"))), 2)   # a log per session

    def test_zone_in_band(self):
        """Issue #10: while heating, each zone of the session says whether its PV is within
        ready_band of its SV; zones not in the session, and every zone when not heating, do not."""
        self.start_service()
        self.oven.heat_step = 0
        self.oven.cards[53][pr.PV] = 55              # Z3: 5 °C under SV 60
        self.oven.cards[54][pr.PV] = 20              # Z4: 40 °C under SV 60
        self.client.request("start", profile=profile(z3=60, z4=60))
        st = self.wait(lambda s: s["heating"] and s["zones"]["Z4"]["sv"] == 60
                       and "in_band" in s["zones"]["Z4"])
        self.assertIs(st["zones"]["Z3"]["in_band"], True)
        self.assertIs(st["zones"]["Z4"]["in_band"], False)
        self.assertNotIn("in_band", st["zones"]["Z5"])
        self.oven.cards[54][pr.PV] = 51              # 9 °C under: inside the 10 °C band
        self.wait(lambda s: s["zones"]["Z4"].get("in_band") is True)
        self.client.request("stop")
        st = self.wait(lambda s: not s["heating"])
        self.assertNotIn("in_band", st["zones"]["Z3"])

    def test_fault_and_reset(self):
        self.start_service(limits=Limits(belt_cool_pv=25))
        self.client.request("start", profile=profile(z3=60))
        self.oven.cards[53][pr.PV] = 200
        st = self.wait(lambda s: s["state"] == "FAULT")
        self.assertIn("over-temperature", st["fault"])
        self.assertEqual(st["session"]["end_reason"], "fault")
        rec = self.record(st)
        self.assertEqual(rec["end_reason"], "fault")
        self.assertIn("over-temperature", rec["end_text"])
        self.assertIsNone(rec["ready_s"])
        self.assert_all_off()
        with self.assertRaises(ServiceError):
            self.client.request("start", profile=profile(z3=60))
        self.oven.cards[53][pr.PV] = 40
        self.assertIn(self.client.request("reset")["status"]["state"], ("COOLING", "IDLE"))
        self.wait(lambda s: s["state"] == "IDLE")

    def test_internal_error_is_a_fault(self):
        self.start_service()
        self.client.request("start", profile=profile(z3=60))
        real, self.sup._update_ready = self.sup._update_ready, lambda zones: 1 / 0
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()):
            st = self.wait(lambda s: s["state"] == "FAULT")
        self.assertIn("internal error", st["fault"])
        self.assert_all_off()
        self.sup._update_ready = real

    def test_shut_down_while_heating(self):
        self.start_service()
        self.client.request("start", profile=profile(z3=60))
        self.service.shut_down()
        self.thread.join(10)
        self.assert_all_off()
        self.assertEqual(self.oven.vfd[pr.VFD_CMD], pr.VFD_RUN)

    def test_dead_socket_server_stops_the_session(self):
        self.start_service()
        self.client.request("start", profile=profile(z3=60))
        self.service.alive = lambda: False                   # nobody could send a stop
        with _quiet_thread():
            self.thread.join(10)
        self.assert_all_off()

    def test_takes_over_an_oven_left_heating(self):
        def left_heating(oven):                              # the service was killed
            for addr in pr.ZONE_ADDRS:
                oven.cards[addr].update({pr.CMD: pr.CMD_HEAT_ON, pr.PV: 60, pr.SV: 60})
            oven.cards[51][pr.AL2] = 400
            oven.vfd.update({pr.VFD_STATUS: 0x0503, 0x2102: 500, 0x2103: 500,
                             pr.VFD_CMD: pr.VFD_RUN})
        self.start_service(left_heating, limits=Limits(belt_cool_pv=40))
        self.wait(lambda s: s["state"] == "COOLING")
        self.assert_all_off()
        self.wait(lambda s: s["state"] == "IDLE")
        self.assertEqual(self.oven.vfd[pr.VFD_CMD], pr.VFD_STOP)

    def test_heat_off_when_the_oven_is_powered_up(self):
        self.start_service()
        everything = pr.ZONE_ADDRS + pr.SENSOR_ADDRS
        self.oven.vfd_silent = True
        self.oven.silent.update(everything)
        self.wait(lambda s: s["state"] == "OFF")
        with self.assertRaisesRegex(ServiceError, "green Start"):
            self.client.request("start", profile=profile(z3=60))
        self.oven.cards[55][pr.CMD] = pr.CMD_HEAT_ON         # a card that remembers
        self.oven.silent.clear()
        self.oven.vfd_silent = False
        self.wait(lambda s: s["state"] == "IDLE")
        self.assert_all_off()

    def test_set_on_a_draft(self):
        self.start_service()
        draft = profile(z3=60, z4=60) | {"draft": True, "version": "rev 1"}
        with self.assertRaisesRegex(ServiceError, "not heating"):
            self.client.request("set", zones={"3": 55})
        self.client.request("start", profile=draft)
        before = self.client.status()
        st = self.client.request("set", zones={"3": 55}, belt_hz=6, version="rev 2",
                                 user="jon")["status"]
        self.assertEqual(st["profile"]["setpoints"][2:4], [55, 60])
        self.assertEqual((st["profile"]["version"], st["profile"]["belt_hz"]), ("rev 2", 6))
        self.assertEqual(len(st["session"]["changes"]), 1)
        self.assertEqual(st["session"]["changes"][0]["user"], "jon")
        self.assertEqual(before["session"]["changes"], [])
        self.assertIn("trips_at", st["zones"]["Z3"])
        self.assertEqual(self.oven.cards[53][pr.SV], 55)
        for bad in [{"zones": {"5": 60}}, {"zones": {"3": 55.5}}, {"zones": {"x": 55}},
                    {"zones": [55]}, {"belt_hz": "6"}, {"zones": {"3": True}}, {}]:
            with self.subTest(bad), self.assertRaises(ServiceError):
                self.client.request("set", **bad)
        self.assertTrue(self.client.status()["heating"])
        self.client.request("stop")
        with self.assertRaisesRegex(ServiceError, "not heating"):
            self.client.request("set", zones={"3": 50})
        text = (self.dir / "logs" / st["session"]["log"]).read_text()
        self.assertIn("CHANGED: Z3 60->55, belt 5.00->6.00 Hz", text)
        [change] = self.record(st)["changes"]
        self.assertEqual((change["user"], change["version"], change["belt_hz"]), ("jon", "rev 2", 6))
        self.assertEqual(change["setpoints"][2:4], [55, 60])
        self.assertGreaterEqual(change["at_s"], 0)

    def test_set_refused_for_a_saved_version(self):
        self.start_service()
        self.client.request("start", profile=profile(z3=60))
        with self.assertRaisesRegex(ServiceError, "not a draft"):
            self.client.request("set", zones={"3": 55})
        self.assertEqual(self.oven.cards[53][pr.SV], 60)

    def test_set_sent_before_a_stop_does_nothing(self):
        sup, oven = make()
        service = Service(sup, tempfile.gettempdir(), out=quiet)
        sup.step()
        sup.start({3: 60})
        change = service.submit("set", {"zones": {"3": 55}})
        service.submit("stop", {})
        service._handle_requests(0)
        self.assertFalse(change.result(0)["ok"])
        self.assertFalse(sup.heating)
        self.assertEqual(oven.cards[53][pr.SV], 60)

    def test_belt_by_hand(self):
        self.start_service()
        st = self.client.request("belt", hz=6)["status"]
        self.assertEqual(st["belt"]["state"], "running")
        time.sleep(0.5)
        self.assertEqual(self.oven.vfd[pr.VFD_CMD], pr.VFD_RUN)   # not stopped as "cool"
        for hz in (99, -1, "5", None):
            with self.subTest(hz), self.assertRaises(ServiceError):
                self.client.request("belt", hz=hz)
        self.client.request("start", profile=profile(z3=60))
        with self.assertRaisesRegex(ServiceError, "IDLE"):
            self.client.request("belt", hz=0)                # rule 10
        self.assertTrue(self.client.status()["heating"])


class _quiet_thread:
    """Swallow the traceback of a service thread that is meant to die."""

    def __enter__(self):
        self.old, threading.excepthook = threading.excepthook, quiet

    def __exit__(self, *exc):
        threading.excepthook = self.old


class TestPortLost(unittest.TestCase):
    def test_unplugged_adapter_faults_then_recovers(self):
        ovens = []

        def factory(port, **kw):
            if ovens and unplugged:
                raise OSError("no such device")
            ovens.append(ovens[0] if ovens else simulated_oven(port, **kw))
            return ovens[0]
        unplugged = []
        bus = Bus("fake", read_only=False, timeout=0.05, gap=0, serial_factory=factory)
        sup = Supervisor(bus, out=quiet)
        sup.start({3: 60})
        oven = ovens[0]
        real = oven.write

        def gone(data):
            raise OSError("device not configured")
        unplugged.append(1)
        oven.write = gone
        with self.assertRaises(PortLost):
            bus.read_registers(51, pr.PV, 1)
        self.assertIn("not configured", bus.port_error)
        for _ in range(Limits().comms_fail_polls):
            sup.step()
        self.assertIs(sup.state, State.FAULT)
        self.assertEqual(len(sup.pending_off), 12)
        oven.write = real
        unplugged.clear()
        sup.step()
        sup.step()
        self.assertIsNone(bus.port_error)
        self.assertEqual(sup.pending_off, [])
        for addr in pr.ZONE_ADDRS:
            self.assertEqual(oven.cards[addr][pr.CMD], pr.CMD_HEAT_OFF)

    def test_starts_without_the_adapter(self):
        """missing_ok (the service): no port at start-up is state OFF, not an
        exit; the port is opened, and the echo checked, when it appears."""
        ovens = []

        def factory(port, **kw):
            if not present:
                raise OSError("No such file or directory")
            if not ovens:
                ovens.append(simulated_oven(port, **kw))
            return ovens[0]
        present = []
        with self.assertRaises(OSError):
            Bus("fake", serial_factory=factory)
        bus = Bus("fake", read_only=False, timeout=0.05, gap=0, serial_factory=factory,
                  missing_ok=True)
        self.assertIn("No such file", bus.port_error)
        self.assertEqual(bus.detect_echo(51), (None, b""))
        sup = Supervisor(bus, out=quiet)
        sup.step()
        self.assertIs(sup.state, State.OFF)
        with self.assertRaises(Refused):
            sup.start({3: 60})
        present.append(1)
        sup.step()
        self.assertIsNone(bus.port_error)
        self.assertIs(sup.state, State.IDLE)
        self.assertFalse(bus.echo)
        self.assertIsNone(bus._echo_due)

    def test_port_is_locked(self):
        import pty
        import serial
        m, s = pty.openpty()
        self.addCleanup(os.close, m)
        self.addCleanup(os.close, s)
        bus = Bus(os.ttyname(s))
        with self.assertRaises(serial.SerialException):
            Bus(os.ttyname(s))
        bus.close()
        Bus(os.ttyname(s)).close()

    def test_full_disk_does_not_stop_a_session(self):
        import contextlib
        import io
        log = Log(None)
        log.f = io.StringIO()

        class Full:
            def writerow(self, row):
                raise OSError("No space left on device")
        log.w = Full()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            log.row("ready", "Z1", (1, 2, 3))
            log.row("ready", "Z1", (1, 2, 3))
        self.assertEqual(err.getvalue().count("SESSION LOG STOPPED"), 1)

    def test_profile_paste_id(self):
        from oven.profile import Profile
        p = Profile.parse(profile(z3=40) | {"paste_id": 2, "source": "draft:7", "version": "3",
                                            "draft": True})
        self.assertEqual(p.as_dict()["paste_id"], 2)
        self.assertIsNone(Profile.parse(profile(z3=40)).as_dict()["paste_id"])
        for bad in ("2", 0, 2.0, True):
            with self.subTest(bad), self.assertRaises(ValueError):
                Profile.parse(profile(z3=40) | {"paste_id": bad})

    def test_record_not_written_is_not_an_error(self):
        import contextlib
        import io
        from oven.profile import Profile
        from oven.sessionrecord import Record
        rec = Record(Path("/nonexistent-folder/session-1.csv"),
                     Profile.parse(profile(z3=40)), "jon", "LAN")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            rec.write()
        self.assertIn("SESSION RECORD NOT WRITTEN", err.getvalue())


class TestConfig(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text(text)
            return opentorchd.load_config(p)

    def test_config(self):
        cfg = self.load('port = "/dev/x"\nui_timeout_s = 60\n[limits]\nmax_sv = 270\n')
        self.assertEqual(Limits(**cfg["limits"]).max_sv, 270)
        for bad in ("prot = 'x'", "ui_timeout_s = 0", "ui_timeout_s = true",
                    "ui_timeout_s = nan", "[limits]\nmax_svv = 1",
                    "[limits]\nmax_sv = '270'", "[limits]\nmax_sv = 0",
                    "[limits]\ncomms_fail_polls = 1.5"):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.load(bad)

    def test_client_without_service(self):
        with self.assertRaises(ServiceLost):
            Client("/tmp/no-such-opentorch.sock")


if __name__ == "__main__":
    unittest.main()
