"""The session log and record reach the disk (fsync) at the right points:
a power cut 20 s into a session left both empty on the Pi (2026-12-22)."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oven import sessionlog, sessionrecord


class TestSync(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def test_log_syncs_events_not_readings(self):
        log = sessionlog.Log(self.dir / "s.csv")
        self.addCleanup(log.close)
        with mock.patch.object(sessionlog.os, "fsync", wraps=os.fsync) as fsync:
            log.readings("heating", {51: (100, 50, 100)})
            self.assertEqual(fsync.call_count, 0)
            log.event("HEAT ON: Z1", out=lambda s: None)
            self.assertEqual(fsync.call_count, 1)
        self.assertIn("HEAT ON: Z1", (self.dir / "s.csv").read_text())

    def test_record_syncs_file_and_folder(self):
        rec = sessionrecord.Record.__new__(sessionrecord.Record)
        rec.path, rec.data = self.dir / "s.json", {"a": 1}
        with mock.patch.object(sessionrecord.os, "fsync", wraps=os.fsync) as fsync:
            rec.write()
            self.assertEqual(fsync.call_count, 2)
        self.assertEqual(json.loads((self.dir / "s.json").read_text()), {"a": 1})
        self.assertFalse((self.dir / "s.json.tmp").exists())


if __name__ == "__main__":
    unittest.main()
