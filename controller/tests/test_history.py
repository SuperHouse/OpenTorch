import unittest

from oven.devices import SensorReading, ZoneStatus
from oven.history import History


class TestHistory(unittest.TestCase):
    def test_columns_gaps_and_window(self):
        now = [1000.0]
        h = History(["Z1", "T1"], window_s=10, clock=lambda: now[0])
        h.add({"Z1": ZoneStatus(20, 100, 150), "T1": SensorReading(21, 100)})
        now[0] += 5
        h.add({"Z1": None, "T1": SensorReading(1360, 0)})       # no reply, open probe
        now[0] += 5
        h.add({"Z1": ZoneStatus(1360, 0, 150)})                  # open zone TC, T1 missing
        got = h.get()
        self.assertEqual(got["times"], [1000000, 1005000, 1010000])
        self.assertEqual(got["series"], {"Z1": [20, None, None], "T1": [21, None, None]})
        now[0] += 6
        h.add({"Z1": ZoneStatus(30, 100, 150), "T1": SensorReading(22, 100)})
        got = h.get()
        self.assertEqual(got["times"], [1010000, 1016000])      # older than 10 s dropped
        self.assertEqual(got["series"]["Z1"], [None, 30])


if __name__ == "__main__":
    unittest.main()
