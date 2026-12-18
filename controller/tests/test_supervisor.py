import unittest

from oven import protocol as pr
from oven.supervisor import ENABLE_SV, Limits, Refused, State, Supervisor

from .test_bus import make_bus
from .test_phase1 import commands, quiet


def make(**kw):
    bus, oven = make_bus(read_only=False)
    oven.require_contactor = True
    oven.cool_step = 1
    return Supervisor(bus, out=quiet, **kw), oven


def heat_ons(oven):
    return [a for a, v in commands(oven) if v == pr.CMD_HEAT_ON]


class TestStart(unittest.TestCase):
    def assert_all_off(self, oven):
        for addr in pr.ZONE_ADDRS:
            self.assertEqual(oven.cards[addr][pr.CMD], pr.CMD_HEAT_OFF, pr.device_name(addr))
        self.assertEqual(oven.cards[51][pr.AL2], 0)

    def test_start_sets_up_and_heats(self):
        sup, oven = make()
        sup.start({3: 60, 4: 70})
        self.assertIs(sup.state, State.HEATING)
        self.assertEqual(oven.cards[53][pr.SV], 60)
        self.assertEqual(oven.cards[54][pr.SV], 70)
        self.assertEqual(oven.cards[51][pr.SV], ENABLE_SV)
        self.assertEqual(oven.cards[51][pr.AL2], 400)
        # every zone off first, then zone 1 on before the others, each once
        cmds = commands(oven)
        first_on = cmds.index((51, pr.CMD_HEAT_ON))
        self.assertEqual({a for a, v in cmds[:first_on]}, set(pr.ZONE_ADDRS))
        self.assertEqual(heat_ons(oven), [51, 53, 54])
        for _ in range(5):
            sup.step()
        self.assertGreater(oven.cards[53][pr.PV], 20)
        self.assertEqual(oven.cards[51][pr.PV], 20)          # enable only

    def test_zone1_heated_keeps_its_sv(self):
        sup, oven = make()
        sup.start({1: 80, 2: 80})
        self.assertEqual(oven.cards[51][pr.SV], 80)
        self.assertEqual(heat_ons(oven), [51, 52])

    def test_refusals_send_nothing_on(self):
        cases = [({}, None), ({13: 60}, None), ({3: 281}, None), ({3: 0}, None),
                 ({3: 60}, lambda o: o.silent.add(60)),
                 ({3: 60}, lambda o: o.cards[57].__setitem__(pr.PV, 90)),
                 ({3: 60}, lambda o: o.cards[51].__setitem__(pr.PV, 1360)),
                 ({3: 60}, lambda o: o.cards[51].__setitem__(pr.PV, ENABLE_SV))]
        for setpoints, prepare in cases:
            with self.subTest(setpoints=setpoints, prepare=prepare):
                sup, oven = make()
                if prepare:
                    prepare(oven)
                with self.assertRaises(Refused):
                    sup.start(setpoints)
                self.assertEqual(heat_ons(oven), [])
                self.assertIs(sup.state, State.IDLE)
                self.assertEqual(sup.setpoints, {})

    def test_sv_readback_failure_refuses(self):
        sup, oven = make()
        real = sup.bus.read_registers
        sup.bus.read_registers = lambda a, r, n: [99] if r == pr.SV else real(a, r, n)
        with self.assertRaises(Refused):
            sup.start({3: 60})
        self.assertEqual(heat_ons(oven), [])

    def test_start_while_heating_refused(self):
        sup, oven = make()
        sup.start({3: 60})
        with self.assertRaises(Refused):
            sup.start({3: 60})
        self.assertEqual(heat_ons(oven), [51, 53])

    def test_heat_on_failure_trips(self):
        sup, oven = make()
        real = sup.bus.write_register

        def write(a, r, v):
            if a == 53 and v == pr.CMD_HEAT_ON:
                oven.drop[53] = 10
            real(a, r, v)
        sup.bus.write_register = write
        sup.start({3: 60})
        self.assertIs(sup.state, State.FAULT)
        self.assertIn("heat-on failed", sup.fault)
        self.assertEqual(oven.cards[51][pr.CMD], pr.CMD_HEAT_OFF)


class TestStop(unittest.TestCase):
    assert_all_off = TestStart.assert_all_off

    def test_stop_is_final(self):
        sup, oven = make()
        sup.start({3: 40})
        while oven.cards[53][pr.PV] < 40:
            sup.step()
        sup.stop()
        self.assertIs(sup.state, State.IDLE)
        self.assert_all_off(oven)
        offs = [a for a, v in commands(oven) if v == pr.CMD_HEAT_OFF]
        self.assertEqual(offs[-12:][:2], [51, 53])           # zone 1 first, then the session
        for _ in range(30):                                  # cools well below SV
            sup.step()
        self.assertLess(oven.cards[53][pr.PV], 30)
        self.assertEqual(heat_ons(oven), [51, 53])

    def test_overtemp_on_heating_zone(self):
        sup, oven = make(limits=Limits(overtemp_margin=10))
        sup.start({3: 60})
        oven.cards[53][pr.PV] = 70
        sup.step()
        self.assertIs(sup.state, State.FAULT)
        self.assertIn("Z3 PV 70", sup.fault)
        self.assert_all_off(oven)

    def test_overtemp_on_other_zone_uses_highest_sv(self):
        sup, oven = make(limits=Limits(overtemp_margin=10))
        sup.start({3: 60, 4: 80})
        oven.cards[60][pr.PV] = 85                           # under 80 + 10: fine
        sup.step()
        self.assertIs(sup.state, State.HEATING)
        oven.cards[60][pr.PV] = 95
        sup.step()
        self.assertIs(sup.state, State.FAULT)
        self.assertIn("Z10", sup.fault)

    def test_overtemp_allows_heat_from_hotter_neighbour(self):
        # the production SVs: Z9/Z10 at 160 beside Z11/Z12 at 255/260
        svs = dict(zip(range(1, 13), [180, 180, 175, 175, 170, 170, 170, 170,
                                      160, 160, 255, 260]))
        sup, oven = make()
        sup.start(svs, belt_hz=5)
        oven.cards[59][pr.PV] = 230                          # Z9: limit 260 + 20
        oven.cards[60][pr.PV] = 230                          # Z10: limit 255 + 20
        sup.step()
        self.assertIs(sup.state, State.HEATING, sup.fault)
        oven.cards[59][pr.PV] = 280
        sup.step()
        self.assertIs(sup.state, State.FAULT)
        self.assertIn("Z9 PV 280 >= 280 (SV of neighbour Z12 + 20)", sup.fault)

    def test_overtemp_own_sv_when_no_hotter_neighbour(self):
        svs = dict(zip(range(1, 13), [180, 180, 175, 175, 170, 170, 170, 170,
                                      160, 160, 255, 260]))
        sup, oven = make()
        sup.start(svs, belt_hz=5)
        oven.cards[52][pr.PV] = 200                          # Z2: own SV 180 is the highest
        sup.step()
        self.assertIs(sup.state, State.FAULT)
        self.assertIn("Z2 PV 200 >= 200 (its SV + 20)", sup.fault)

    def test_overtemp_ignores_neighbours_not_heating(self):
        sup, oven = make(limits=Limits(overtemp_margin=10))
        sup.start({9: 60})                                   # Z11/Z12 not in the session
        oven.cards[59][pr.PV] = 70
        sup.step()
        self.assertIs(sup.state, State.FAULT)
        self.assertIn("Z9 PV 70 >= 70 (its SV + 10)", sup.fault)

    def test_neighbour_map_is_symmetric(self):
        from oven.supervisor import ZONE_NEIGHBOURS
        self.assertEqual(set(ZONE_NEIGHBOURS), set(range(1, 13)))
        for z, near in ZONE_NEIGHBOURS.items():
            self.assertNotIn(z, near)
            for m in near:
                self.assertIn(z, ZONE_NEIGHBOURS[m], f"Z{z} -> Z{m}")

    def test_open_thermocouple_trips(self):
        sup, oven = make()
        sup.start({3: 60})
        oven.cards[56][pr.PV] = 1360
        sup.step()
        self.assertIs(sup.state, State.FAULT)
        self.assertIn("open thermocouple", sup.fault)

    def test_single_misses_tolerated_and_counted(self):
        sup, oven = make()
        sup.start({3: 60})
        for _ in range(4):
            oven.drop[55] = 1                                # one miss, retry succeeds
            sup.step()
        oven.drop[58] = 2                                    # one failed poll
        sup.step()
        self.assertIs(sup.state, State.HEATING)
        self.assertEqual(sup.stats["Z5"]["missed"], 4)
        self.assertEqual(sup.stats["Z5"]["retried"], 4)
        self.assertEqual(sup.stats["Z5"]["failed"], 0)
        self.assertEqual(sup.stats["Z8"]["failed"], 1)

    def test_misses_are_logged(self):
        rows = []
        sup, oven = make()
        sup.log.row = lambda state, dev, vals, note="": rows.append((dev, note))
        oven.corrupt.add(55)
        sup.step()
        misses = [n for d, n in rows if d == "Z5" and n.startswith("miss:")]
        self.assertEqual(len(misses), Limits().read_tries)
        self.assertIn("CRC", misses[0])

    def test_comms_loss_trips_and_retries_heat_off(self):
        sup, oven = make()
        sup.start({3: 60})
        oven.silent.add(55)
        for _ in range(Limits().comms_fail_polls):
            sup.step()
        self.assertIs(sup.state, State.FAULT)
        self.assertIn("Z5", sup.fault)
        self.assertEqual([z.name for z in sup.pending_off], ["Z5"])
        with self.assertRaises(Refused):
            sup.reset()                                      # Z5 off not confirmed
        oven.silent.clear()
        sup.step()
        self.assertEqual(sup.pending_off, [])
        self.assert_all_off(oven)
        sup.reset()
        self.assertIs(sup.state, State.IDLE)
        sup.start({3: 60})                                   # a new explicit start works
        self.assertIs(sup.state, State.HEATING)

    def test_fault_is_latched(self):
        sup, oven = make()
        sup.start({3: 60})
        oven.cards[53][pr.PV] = 200
        sup.step()
        sup.stop()
        self.assertIs(sup.state, State.FAULT)
        with self.assertRaises(Refused):
            sup.start({3: 60})

    def test_bus_silent_while_idle_is_off_not_a_fault(self):
        sup, oven = make()
        oven.silent.update(pr.ZONE_ADDRS)
        sup.step()
        self.assertTrue(sup.bus_silent)
        self.assertIs(sup.state, State.OFF)
        self.assertIsNone(sup.fault)

    def test_sensors_and_vfd_polled(self):
        sup, oven = make(sensors=True, vfd_every=2)
        oven.cards[72][pr.PV], oven.cards[72][pr.OUT] = 1360, 0
        r = sup.step()
        self.assertTrue(r["T2"].open)
        self.assertFalse(r["T1"].open)
        self.assertEqual(r["VFD"]["state"], "stopped")
        self.assertNotIn("VFD", sup.step())
        self.assertIn("VFD", sup.step())
        self.assertEqual(sup.bus.mode, "card")


class TestConveyor(unittest.TestCase):
    assert_all_off = TestStart.assert_all_off

    def heat_to(self, sup, oven, sv=40, **kw):
        sup.start({3: sv}, belt_hz=5, **kw)
        while oven.cards[53][pr.PV] < sv:
            sup.step()

    def test_belt_runs_before_any_card_setup(self):
        sup, oven = make()
        sup.start({3: 60}, belt_hz=5)
        self.assertIs(sup.state, State.HEATING)
        self.assertEqual(oven.vfd[pr.VFD_FREQ], 500)
        self.assertEqual(oven.vfd[pr.VFD_CMD], pr.VFD_RUN)
        frames = [f for _, f in oven.writes]
        run = frames.index(pr.vfd_write_request(pr.VFD_CMD, pr.VFD_RUN))
        self.assertLess(run, frames.index(pr.write_request(53, pr.SV, 60)))
        self.assertLess(run, frames.index(pr.write_request(51, pr.AL2, 400)))
        self.assertLess(run, frames.index(pr.write_request(51, pr.CMD, pr.CMD_HEAT_ON)))

    def test_belt_refusals_send_nothing_on(self):
        cases = [({3: 101}, None, None),                     # hot SV needs the belt
                 ({3: 60}, 16, None),                        # over max_belt_hz
                 ({3: 60}, 5, lambda o: setattr(o, "vfd_stuck", True)),
                 ({3: 60}, 5, lambda o: setattr(o, "vfd_silent", True)),
                 ({3: 60}, 5, lambda o: o.vfd.__setitem__(pr.VFD_ERROR, 3))]
        for setpoints, hz, prepare in cases:
            with self.subTest(setpoints=setpoints, hz=hz, prepare=prepare):
                sup, oven = make()
                if prepare:
                    prepare(oven)
                with self.assertRaises(Refused):
                    sup.start(setpoints, belt_hz=hz)
                self.assertEqual(heat_ons(oven), [])
                self.assertEqual(oven.cards[51][pr.AL2], 0)
                # IDLE means the belt is stopped: not known with a silent VFD
                self.assertIs(sup.state, State.COOLING if oven.vfd_silent else State.IDLE)

    def test_refused_start_stops_belt_on_cold_oven(self):
        sup, oven = make()
        oven.vfd[pr.VFD_ERROR] = 3
        with self.assertRaises(Refused):
            sup.start({3: 60}, belt_hz=5)
        self.assertEqual(oven.vfd[pr.VFD_CMD], pr.VFD_STOP)
        self.assertIsNone(sup.belt)

    def test_no_belt_allowed_at_low_sv(self):
        sup, oven = make()
        sup.start({3: 100})
        self.assertIs(sup.state, State.HEATING)
        self.assertEqual(oven.vfd[pr.VFD_CMD], 0)            # never written

    def test_belt_runs_after_stop_until_cool(self):
        sup, oven = make(limits=Limits(belt_cool_pv=30))
        self.heat_to(sup, oven)
        sup.stop()
        self.assert_all_off(oven)
        pvs = []
        while sup.belt is not None:
            self.assertEqual(oven.vfd[pr.VFD_CMD], pr.VFD_RUN)
            sup.step()
            pvs.append(oven.cards[53][pr.PV])
        self.assertEqual(oven.vfd[pr.VFD_CMD], pr.VFD_STOP)
        self.assertLess(pvs[-1], 30)
        self.assertGreaterEqual(pvs[-2], 30)                 # stopped on the first cool poll
        self.assertEqual(heat_ons(oven), [51, 53])           # stop is still final

    def test_open_thermocouple_keeps_belt_running(self):
        sup, oven = make(limits=Limits(belt_cool_pv=30))
        self.heat_to(sup, oven)
        sup.stop()
        oven.cards[60][pr.PV] = 1360
        for _ in range(40):
            sup.step()
        self.assertEqual(oven.vfd[pr.VFD_CMD], pr.VFD_RUN)
        self.assertEqual(sup.belt, 5)

    def test_belt_stopping_while_heating_trips(self):
        for name, prepare in [
                ("stopped", lambda o: o.vfd.__setitem__(pr.VFD_STATUS, 0x0500)),
                ("error", lambda o: o.vfd.__setitem__(pr.VFD_ERROR, 6)),
                ("frequency", lambda o: o.vfd.__setitem__(0x2102, 100))]:
            with self.subTest(name):
                sup, oven = make(limits=Limits(belt_cool_pv=10))   # below ambient
                sup.start({3: 60}, belt_hz=5)
                sup.step()
                self.assertIs(sup.state, State.HEATING)
                prepare(oven)
                sup.step()
                self.assertIs(sup.state, State.FAULT)
                self.assertIn("conveyor", sup.fault)
                self.assert_all_off(oven)
                self.assertEqual(sup.belt, 5)                # still ours to stop when cool

    def test_vfd_comms_loss_trips(self):
        sup, oven = make()
        sup.start({3: 60}, belt_hz=5)
        oven.vfd_silent = True
        for _ in range(Limits().comms_fail_polls - 1):
            sup.step()
        self.assertIs(sup.state, State.HEATING)              # misses are tolerated
        sup.step()
        self.assertIs(sup.state, State.FAULT)
        self.assertIn("VFD", sup.fault)
        self.assert_all_off(oven)

    def test_fault_keeps_belt_running_until_cool(self):
        sup, oven = make(limits=Limits(belt_cool_pv=30, overtemp_margin=5))
        self.heat_to(sup, oven, sv=40)
        oven.cards[53][pr.PV] = 50
        sup.step()
        self.assertIs(sup.state, State.FAULT)
        self.assertEqual(oven.vfd[pr.VFD_CMD], pr.VFD_RUN)
        while sup.belt is not None:
            sup.step()
        self.assertEqual(oven.vfd[pr.VFD_CMD], pr.VFD_STOP)


class TestChange(unittest.TestCase):
    """Safety rule 12: new settings during a session."""

    SVS = dict(zip(range(1, 13), [180, 180, 175, 175, 170, 170, 170, 170,
                                  160, 160, 255, 260]))

    def run_at_sv(self, svs=None, belt_hz=5):
        self.now = 0.0
        sup, oven = make(clock=lambda: self.now)
        svs = svs or self.SVS
        sup.start(svs, belt_hz=belt_hz)
        oven.heat_step = 0
        for n, sv in svs.items():
            oven.cards[50 + n][pr.PV] = sv
        sup.step()
        self.now = 181
        sup.step()
        self.assertIs(sup.state, State.READY)
        return sup, oven

    def pv(self, sup, oven, zone, pv):
        oven.cards[50 + zone][pr.PV] = pv
        sup.step()
        return sup.state

    def test_change_writes_only_what_changes(self):
        sup, oven = self.run_at_sv()
        n = len(oven.writes)
        sup.change({11: 250, 12: 260}, 5.5)
        self.assertEqual(oven.cards[61][pr.SV], 250)
        self.assertEqual(sup.setpoints[11], 250)
        self.assertEqual((oven.vfd[pr.VFD_FREQ], sup.belt), (550, 5.5))
        self.assertEqual(len(oven.writes) - n, 3)            # SV, its read-back, belt
        self.assertIs(sup.state, State.HEATING)              # settles again
        sup.step()
        self.assertIs(sup.state, State.HEATING, sup.fault)
        self.assertEqual(len(heat_ons(oven)), 12)            # only those of start()

    def test_ready_needs_a_new_hold(self):
        sup, oven = self.run_at_sv()
        sup.change({2: 178})
        sup.step()
        self.now += 170
        sup.step()
        self.assertIs(sup.state, State.HEATING)
        self.now += 20
        sup.step()
        self.assertIs(sup.state, State.READY)

    def test_limit_goes_up_at_once(self):
        sup, oven = self.run_at_sv()
        sup.change({12: 270})
        self.assertEqual(sup.trip_limit(12), (290, None))
        self.assertEqual(sup.trip_limit(9), (290, None))     # neighbour of Z12
        self.assertIs(self.pv(sup, oven, 12, 285), State.HEATING)

    def test_limit_follows_the_pv_down(self):
        sup, oven = self.run_at_sv({2: 200, 3: 100})
        sup.change({2: 120})                                 # an 80 °C cut does not trip
        self.assertEqual(sup.trip_limit(8), (140, None))     # cold: lower limit at once
        self.assertEqual(sup.trip_limit(2), (220, 140))
        for pv in (200, 180, 150):
            self.assertIs(self.pv(sup, oven, 2, pv), State.HEATING, sup.fault)
        self.assertEqual(sup.trip_limit(2), (170, 140))
        for pv in (140, 139, 141, 136):                      # noise at the new limit
            self.assertIs(self.pv(sup, oven, 2, pv), State.HEATING, sup.fault)
        self.assertEqual(sup.trip_limit(2), (156, 140))
        self.assertIs(self.pv(sup, oven, 2, 134), State.HEATING)
        self.assertEqual(sup.trip_limit(2), (140, None))
        self.assertIs(self.pv(sup, oven, 2, 140), State.FAULT)
        self.assertIn("Z2 PV 140 >= 140 (its SV + 20)", sup.fault)

    def test_rising_again_on_the_way_down_trips(self):
        sup, oven = self.run_at_sv({2: 200, 3: 100})
        sup.change({2: 120})
        self.pv(sup, oven, 2, 170)
        self.assertIs(self.pv(sup, oven, 2, 189), State.HEATING)
        self.assertIs(self.pv(sup, oven, 2, 190), State.FAULT)
        self.assertIn("on the way down", sup.fault)

    def test_card_that_does_not_cool_still_trips_at_the_old_limit(self):
        sup, oven = self.run_at_sv({2: 200, 3: 100})
        sup.change({2: 120})
        self.assertIs(self.pv(sup, oven, 2, 220), State.FAULT)

    def test_neighbours_and_zones_not_in_the_session_are_held_too(self):
        sup, oven = self.run_at_sv({11: 255, 12: 260, 9: 160})
        oven.cool_step = 0
        self.pv(sup, oven, 9, 230)                           # heated by Z11/Z12
        self.pv(sup, oven, 10, 230)                          # not in the session
        sup.change({11: 190, 12: 190})
        sup.step()
        self.assertTrue(sup.heating, sup.fault)
        self.assertEqual(sup.trip_limit(9), (250, 210))
        self.assertEqual(sup.trip_limit(10), (250, 210))

    def test_second_change_while_held(self):
        sup, oven = self.run_at_sv({2: 200, 3: 100})
        sup.change({2: 120})
        self.pv(sup, oven, 2, 170)                           # held at 190
        sup.change({2: 110})
        self.assertEqual(sup.trip_limit(2), (190, 130))      # not back up to 220
        sup.change({2: 200})
        self.assertEqual(sup.trip_limit(2), (220, None))

    def test_missed_poll_keeps_the_held_limit(self):
        sup, oven = self.run_at_sv({2: 200, 3: 100})
        sup.change({2: 120})
        oven.drop[52] = 2
        sup.step()
        self.assertEqual(sup.trip_limit(2), (220, 140))

    def test_held_limits_do_not_reach_the_next_session(self):
        sup, oven = self.run_at_sv({2: 200, 3: 100})
        sup.change({2: 120})
        sup.stop()
        with self.assertRaises(Refused):                     # still at 200
            sup.start({2: 120, 3: 100}, belt_hz=5)
        oven.cards[52][pr.PV] = 100
        sup.start({2: 120, 3: 100}, belt_hz=5)
        self.assertEqual(sup.trip_limit(2), (140, None))

    def test_refusals_write_nothing(self):
        sup, oven = self.run_at_sv({2: 90, 3: 80}, belt_hz=5)
        n = len(oven.writes)
        for svs, hz in [({4: 60}, None), ({1: 60}, None), ({13: 60}, None), ({2: 0}, None),
                        ({2: 281}, None), ({2: -5}, None), ({2: 95, 3: 300}, None),
                        ({}, 0), ({}, 16), ({}, float("nan")), ({}, None), (None, None),
                        ({2: 90}, 5)]:
            with self.subTest(svs=svs, hz=hz), self.assertRaises(Refused):
                sup.change(svs, hz)
        self.assertEqual(len(oven.writes), n)
        self.assertEqual(sup.setpoints, {2: 90, 3: 80})
        self.assertIs(sup.state, State.READY)

    def test_no_belt_session_keeps_its_limit(self):
        sup, oven = self.run_at_sv({2: 90}, belt_hz=None)
        for svs, hz in [({2: 101}, None), ({2: 95}, 5)]:
            with self.assertRaises(Refused):
                sup.change(svs, hz)
        sup.change({2: 100})

    def test_cannot_start_heating(self):
        sup, oven = self.run_at_sv()
        sup.stop()
        n = len(oven.writes)
        with self.assertRaises(Refused):
            sup.change({2: 170})
        self.assertEqual(len(oven.writes), n)

    def test_failed_write_is_a_fault(self):
        for name, prepare in [("card", lambda o: o.silent.add(61)),
                              ("belt", lambda o: setattr(o, "vfd_silent", True))]:
            with self.subTest(name):
                sup, oven = self.run_at_sv()
                prepare(oven)
                sup.change({2: 170, 11: 250}, 5.5)
                self.assertIs(sup.state, State.FAULT)
                self.assertIn("changing the settings failed", sup.fault)
                self.assertEqual(oven.cards[51][pr.CMD], pr.CMD_HEAT_OFF)
                self.assertEqual(oven.cards[51][pr.AL2], 0)


class TestStates(unittest.TestCase):
    """The six oven states (replacement-plan.md, "Oven states")."""

    assert_all_off = TestStart.assert_all_off

    def make(self, **kw):
        self.now = 0.0
        self.events = []
        sup, oven = make(clock=lambda: self.now, **kw)
        sup.out = self.events.append
        return sup, oven

    def settle(self, sup, oven, pvs):
        """Put zones at fixed PVs (the simulator then holds them there only
        while PV >= SV or the zone is off)."""
        oven.heat_step = 0
        for zone, pv in pvs.items():
            oven.cards[50 + zone][pr.PV] = pv

    def poll_for(self, sup, seconds, every=2):
        end = self.now + seconds
        while self.now < end:
            self.now += every
            sup.step()

    def ready(self, **kw):
        sup, oven = self.make(**kw)
        sup.start({3: 60, 4: 80}, belt_hz=5)
        self.settle(sup, oven, {3: 63, 4: 76})
        sup.step()
        self.poll_for(sup, 180)
        self.assertIs(sup.state, State.READY)
        return sup, oven

    def test_ready_after_hold(self):
        sup, oven = self.make()
        sup.start({3: 60, 4: 80})
        self.settle(sup, oven, {3: 70, 4: 70})               # both at the edge of the band
        sup.step()
        self.poll_for(sup, 178)
        self.assertIs(sup.state, State.HEATING)
        self.poll_for(sup, 2)
        self.assertIs(sup.state, State.READY)
        self.assertTrue(sup.heating)
        self.assertTrue(any("HEATING -> READY" in e for e in self.events))

    def test_leaving_the_band_restarts_the_hold(self):
        sup, oven = self.make()
        sup.start({3: 60, 4: 80})
        self.settle(sup, oven, {3: 60, 4: 80})
        self.poll_for(sup, 170)
        self.settle(sup, oven, {3: 71})                      # overshoot, one poll
        self.poll_for(sup, 2)
        self.settle(sup, oven, {3: 60})
        self.poll_for(sup, 170)
        self.assertIs(sup.state, State.HEATING)
        self.poll_for(sup, 20)
        self.assertIs(sup.state, State.READY)

    def test_enable_only_zone_1_does_not_count(self):
        sup, oven = self.ready()                             # Z1 at 20 with SV 5
        self.assertNotIn(1, sup.setpoints)

    def test_missed_poll_neither_restarts_nor_completes_the_hold(self):
        sup, oven = self.make()
        sup.start({3: 60, 4: 80})
        self.settle(sup, oven, {3: 60, 4: 80})
        self.poll_for(sup, 100)
        oven.drop[53] = 2                                    # one failed poll
        self.poll_for(sup, 80)
        oven.drop[53] = 2
        self.poll_for(sup, 2)                                # the hold is up, Z3 is missing
        self.assertIs(sup.state, State.HEATING)
        self.poll_for(sup, 2)
        self.assertIs(sup.state, State.READY)

    def test_ready_lost_after_a_minute_outside(self):
        sup, oven = self.ready()
        self.settle(sup, oven, {4: 60})                      # a board load: 20 below SV
        self.poll_for(sup, 50)
        self.settle(sup, oven, {4: 70})                      # back within 15: timer restarts
        self.poll_for(sup, 2)
        self.settle(sup, oven, {4: 60})
        self.poll_for(sup, 60)
        self.assertIs(sup.state, State.READY)
        self.poll_for(sup, 2)
        self.assertIs(sup.state, State.HEATING)
        self.assertEqual(heat_ons(oven), [51, 53, 54])       # no heat command sent again
        self.settle(sup, oven, {4: 80})
        self.poll_for(sup, 184)
        self.assertIs(sup.state, State.READY)

    def test_safety_rules_apply_in_ready(self):
        for name, prepare, text in [
                ("over-temperature", lambda o: o.cards[54].__setitem__(pr.PV, 100), "Z4"),
                ("comms", lambda o: o.silent.add(55), "Z5"),
                ("belt", lambda o: o.vfd.__setitem__(pr.VFD_STATUS, 0x0500), "conveyor"),
                ("all silent", lambda o: (o.silent.update(pr.ZONE_ADDRS),
                                          setattr(o, "vfd_silent", True)), "comms loss")]:
            with self.subTest(name):
                sup, oven = self.ready()
                prepare(oven)
                self.poll_for(sup, 2 * Limits().comms_fail_polls)
                self.assertIs(sup.state, State.FAULT)
                self.assertIn(text, sup.fault)
                oven.silent.clear()
                self.poll_for(sup, 30)
                self.assert_all_off(oven)

    def test_start_refused_in_heating_and_ready(self):
        sup, oven = self.ready()
        with self.assertRaises(Refused):
            sup.start({3: 60})
        self.assertIs(sup.state, State.READY)

    def test_stop_cools_then_idle(self):
        sup, oven = self.ready(limits=Limits(belt_cool_pv=30))
        sup.stop()
        self.assertIs(sup.state, State.COOLING)
        self.assert_all_off(oven)
        while sup.state is State.COOLING:
            sup.step()
        self.assertIs(sup.state, State.IDLE)
        self.assertEqual(oven.vfd[pr.VFD_CMD], pr.VFD_STOP)
        self.assertLess(max(oven.cards[a][pr.PV] for a in pr.ZONE_ADDRS), 30)

    def test_stop_without_belt_still_cools(self):
        sup, oven = self.make()
        sup.start({3: 100})
        self.settle(sup, oven, {3: 100})
        sup.step()
        sup.stop()
        self.assertIs(sup.state, State.COOLING)
        while sup.state is State.COOLING:
            sup.step()
        self.assertEqual(oven.cards[53][pr.PV], 79)
        self.assertEqual(oven.vfd[pr.VFD_CMD], 0)            # never written

    def test_restart_while_cooling(self):
        sup, oven = self.ready(limits=Limits(belt_cool_pv=30))
        sup.stop()
        sup.step()
        sup.start({3: 60, 4: 80}, belt_hz=6)
        self.assertIs(sup.state, State.HEATING)
        self.assertEqual(sup.belt, 6)
        self.poll_for(sup, 2)                                # READY needs a new hold
        self.assertIs(sup.state, State.HEATING)

    def test_refused_restart_goes_on_cooling(self):
        sup, oven = self.ready(limits=Limits(belt_cool_pv=30))
        sup.stop()
        n = len(heat_ons(oven))
        # Z4 at 76 is over the limit for its own new SV, though under 100 + 20:
        # it would trip on the first poll
        for setpoints in ({4: 50}, {4: 50, 12: 100}, {3: 300}):
            with self.assertRaises(Refused):
                sup.start(setpoints, belt_hz=5)
            self.assertIs(sup.state, State.COOLING)
        self.assertEqual(len(heat_ons(oven)), n)
        self.assertEqual(oven.vfd[pr.VFD_CMD], pr.VFD_RUN)

    def test_fault_reset_cools_then_idle(self):
        sup, oven = self.ready(limits=Limits(belt_cool_pv=30))
        oven.cards[54][pr.PV] = 120
        sup.step()
        self.assertIs(sup.state, State.FAULT)
        sup.reset()
        self.assertIs(sup.state, State.COOLING)
        self.assertIsNone(sup.fault)
        while sup.state is State.COOLING:
            sup.step()
        self.assertIs(sup.state, State.IDLE)

    def power_off(self, oven):
        oven.silent.update(pr.ZONE_ADDRS + pr.SENSOR_ADDRS)
        oven.vfd_silent = True

    def power_on(self, oven):
        oven.silent.clear()
        oven.vfd_silent = False

    def test_off_and_back(self):
        sup, oven = self.make(sensors=True)
        self.power_off(oven)
        sup.step()
        self.assertIs(sup.state, State.OFF)
        n = len(oven.writes)
        r = sup.step()
        self.assertEqual(len(oven.writes) - n, Limits().read_tries)   # one card tried
        self.assertEqual(len(r), 16)
        self.assertFalse(any(r.values()))
        with self.assertRaisesRegex(Refused, "green Start"):
            sup.start({3: 60})
        self.power_on(oven)
        oven.silent.add(51)                                  # one dead card is not OFF
        for _ in range(2):
            sup.step()
        self.assertIs(sup.state, State.IDLE)

    def test_one_answering_device_is_not_off(self):
        sup, oven = self.make()
        oven.silent.update(a for a in pr.ZONE_ADDRS if a != 60)
        sup.step()
        self.assertIs(sup.state, State.IDLE)

    def test_idle_shutdown_while_cooling(self):
        sup, oven = self.ready(limits=Limits(belt_cool_pv=30))
        sup.stop()
        self.power_off(oven)
        sup.step()
        self.assertIs(sup.state, State.OFF)
        self.power_on(oven)
        oven.vfd[pr.VFD_STATUS] = 0x0500                     # the drive lost power
        runs = [f for _, f in oven.writes].count(pr.vfd_write_request(pr.VFD_CMD, pr.VFD_RUN))
        sup.step()
        self.assertIs(sup.state, State.IDLE)
        self.assertIsNone(sup.belt)
        self.assertEqual([f for _, f in oven.writes].count(
            pr.vfd_write_request(pr.VFD_CMD, pr.VFD_RUN)), runs)      # not started again

    def test_bus_break_while_cooling_goes_on_cooling(self):
        sup, oven = self.ready(limits=Limits(belt_cool_pv=30))
        sup.stop()
        self.power_off(oven)
        sup.step()
        self.power_on(oven)                                  # the belt kept running
        sup.step()
        self.assertIs(sup.state, State.COOLING)
        while sup.state is State.COOLING:
            sup.step()
        self.assertEqual(oven.vfd[pr.VFD_CMD], pr.VFD_STOP)

    def test_fault_stays_latched_through_power_off(self):
        sup, oven = self.ready()
        self.power_off(oven)                                 # e.g. the red Stop
        while sup.state is not State.FAULT:
            self.poll_for(sup, 2)
        self.poll_for(sup, 10)
        self.assertIs(sup.state, State.FAULT)
        self.assertEqual(len(sup.pending_off), 12)
        self.power_on(oven)                                  # cards still commanded on
        self.poll_for(sup, 4)
        self.assertEqual(sup.pending_off, [])
        self.assertIs(sup.state, State.FAULT)
        self.assertEqual(oven.cards[53][pr.CMD], pr.CMD_HEAT_OFF)
        sup.reset()
        self.assertIsNot(sup.state, State.FAULT)

    def test_old_misses_do_not_count_in_a_new_session(self):
        sup, oven = self.make()
        for _ in range(Limits().comms_fail_polls):
            oven.drop[55] = 2
            sup.step()
        sup.start({3: 60})
        oven.drop[55] = 2
        sup.step()
        self.assertIs(sup.state, State.HEATING, sup.fault)


if __name__ == "__main__":
    unittest.main()
