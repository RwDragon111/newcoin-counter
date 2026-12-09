from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from newcoin.ledger import Ledger
from newcoin.web import Station
from tests.test_station import FakeSheets


class WebStationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        with patch("newcoin.web.GoogleSheets.from_environment", return_value=None):
            self.station = Station(self.root)
        self.station.post("house", {"code": "H1", "name": "Север"})
        self.valid = {"receipt": "A-1", "portion": 1, "house": "H1", "direction": "приход",
                      "operator": "Кассир", "method": "камера", "counts": [0,1,0,0,0],
                      "checked": True, "scan_id": "example"}
        self.station.scans["example"] = (self.valid["counts"], None)
        self.station.revision = "synthetic"

    def test_confirm_uses_checked_scan_and_consumes_it_for_one_portion(self):
        for bad in ({"checked": False}, {"counts": [0,0,0,0,1]}, {"scan_id": "missing"}):
            with self.assertRaises(ValueError):
                self.station.post("confirm", {**self.valid, **bad})
        one = self.station.post("confirm", self.valid)
        two = self.station.post("confirm", self.valid)
        self.assertEqual(one["entry_id"], two["entry_id"])
        self.assertFalse(two["created"])
        with self.assertRaises(ValueError):
            self.station.post("confirm", {**self.valid, "portion": 2})
        self.assertEqual(len(self.station.state()["entries"]), 1)

    def test_busy_and_storno(self):
        with self.station.lock, self.assertRaises(BlockingIOError):
            self.station.post("analyze", {})
        key = self.station.post("confirm", self.valid)["entry_id"]
        reversal = {"entry_id": key, "operator": "Кассир", "note": "Сверка"}
        self.station.post("reverse", reversal)
        self.station.post("reverse", reversal)
        self.assertEqual([r["total"] for r in self.station.state()["entries"]], [-2, 2])

    def test_server_delivers_old_queue_to_stub_only(self):
        self.station.post("confirm", self.valid)
        with patch("newcoin.web.GoogleSheets.from_environment", return_value=FakeSheets()):
            new = Station(self.root)
        try:
            for _ in range(100):
                if new.state()["entries"][0]["status"] == "sent":
                    break
                time.sleep(0.02)
            self.assertEqual(new.state()["entries"][0]["status"], "sent")
        finally:
            new.stop.set()
