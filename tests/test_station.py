import csv
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from newcoin.io import save_image
from newcoin.ledger import Ledger, export_csv
from newcoin.sync import AUTO, MANUAL, HEADERS, GoogleSheets, SyncError, UnknownAppend, sheet_row, sync_once
from tests.test_vision import RADII, calibrate, render


def mixed_frame():
    centers = [(110, 100), (275, 190), (420, 320), (590, 450), (750, 560)]
    return render([(center, RADII[denomination], index % 2 == 0, index / 7)
                   for index, (denomination, center) in enumerate(zip(RADII, centers))])[0]


class FakeSheets:
    def __init__(self):
        self.rows = {AUTO: [], MANUAL: []}
        self.writes = 0
        self.offline = False
        self.lost = None

    def read(self, tab):
        if self.offline:
            raise SyncError("Отключена сеть.")
        return self.rows[tab][:]

    def append(self, row):
        self.writes += 1
        if self.lost != "before":
            self.rows[AUTO].append(row)
        if self.lost:
            raise UnknownAppend()


class LedgerAndSyncTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.ledger = Ledger(self.path / "journal.sqlite3")
        self.ledger.add_house("H-1", "Север")

    def record(self, receipt="R-1", portion=1, quantities=(1, 2, 0, 0, 1)):
        return self.ledger.confirm(receipt, portion, "h-1", "приход", quantities,
                                   "Тест", "вручную", "Проверка")

    def test_local_duplicate_conflict_storno_csv_backup(self):
        key, created = self.record()
        self.assertTrue(created)
        self.assertEqual(self.record("r-1"), (key, False))
        with self.assertRaisesRegex(ValueError, "занят"):
            self.record(quantities=(1, 0, 0, 0, 0))
        reversal, created = self.ledger.reverse(key, "Тест", "Учебное сторно")
        self.assertTrue(created)
        self.assertEqual(self.ledger.reverse(key, "Тест", "Учебное сторно"), (reversal, False))
        export_csv(self.ledger, self.path / "csv")
        with (self.path / "csv/houses.csv").open(encoding="utf-8-sig") as stream:
            self.assertEqual(list(csv.DictReader(stream))[0]["revenue"], "0")
        self.ledger.backup(self.path / "copy.sqlite3")
        self.assertEqual(Ledger(self.path / "copy.sqlite3").entries(), self.ledger.entries())
        self.assertEqual(len(self.ledger.pending()), 2)

    def test_outage_manual_parallel_lost_append_response_and_restart(self):
        key, _ = self.record()
        sheets = FakeSheets()
        sheets.offline = True
        sync_once(self.ledger, sheets)
        self.assertEqual(sheets.writes, 0)
        self.assertEqual(self.ledger.entries()[0]["status"], "queued")
        sheets.offline = False
        sheets.lost = "after"
        manual = [None, None, "OTHER", 1, "H-1", "выдача", 0, 0, 1, 0, 0, 1, 5, "вручную", True, ""]
        sheets.rows[MANUAL].append(manual)
        sync_once(self.ledger, sheets)
        self.assertEqual(self.ledger.entries()[0]["status"], "unknown")
        reopened = Ledger(self.ledger.path)
        sync_once(reopened, sheets)
        self.assertEqual(sheets.writes, 1)
        self.assertEqual(sheets.rows[MANUAL], [manual])
        self.assertEqual(sheets.rows[AUTO][0][0], key)
        self.assertEqual(reopened.entries()[0]["status"], "sent")

    def test_unknown_missing_is_never_resent_and_conflict_is_visible(self):
        key, _ = self.record()
        sheets = FakeSheets()
        sheets.lost = "before"
        sync_once(self.ledger, sheets)
        sync_once(self.ledger, sheets)
        self.assertEqual(sheets.writes, 1)
        self.assertEqual(self.ledger.entries()[0]["status"], "unknown")
        manual = sheet_row(self.ledger.entries()[0])
        manual[0] = "different-id"
        sheets.rows[MANUAL].append(manual)
        sync_once(self.ledger, sheets)
        self.assertEqual(sheets.writes, 1)
        self.assertEqual(self.ledger.entries()[0]["status"], "review")

    def test_storno_sync_reads_original_and_sends_once(self):
        key, _ = self.record()
        self.ledger.reverse(key, "Тест", "Ошиблись")
        sheets = FakeSheets()
        sync_once(self.ledger, sheets)
        sync_once(self.ledger, sheets)
        self.assertEqual(sheets.writes, 2)
        self.assertEqual(sheets.rows[AUTO][1][15], key)
        self.assertEqual(sheets.rows[AUTO][1][12], -25)

    def test_google_client_builds_request_and_checks_response(self):
        class FakeResponse:
            def __init__(self, payload):
                self.status_code = 200
                self.payload = payload

            def json(self):
                return self.payload

        class FakeSession:
            def get(self, url, **kwargs):
                self.get_args = url, kwargs
                return FakeResponse({"values": [list(HEADERS)]})

            def post(self, url, **kwargs):
                self.post_args = url, kwargs
                return FakeResponse({"updates": {"updatedRows": 1, "updatedRange": "A2:P2",
                                                "updatedData": {"values": kwargs["json"]["values"]}}})

        session = FakeSession()
        sheets = GoogleSheets("targetExample123456789", session)
        self.assertEqual(sheets.read(MANUAL), [])
        self.record()
        row = sheet_row(self.ledger.entries()[0])
        sheets.append(row)
        self.assertTrue(session.post_args[0].endswith(":append"))
        self.assertEqual(session.post_args[1]["params"]["insertDataOption"], "INSERT_ROWS")
        self.assertEqual(session.post_args[1]["params"]["valueInputOption"], "RAW")


class EntryPointTests(unittest.TestCase):
    def test_cli_analyze_annotation_and_refusal(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            calibrate().save(path / "calibration.npz")
            save_image(path / "порция.png", mixed_frame())
            cmd = [sys.executable, "-m", "newcoin", "--data-dir", folder, "analyze"]
            env = {**os.environ, "PYTHONUTF8": "1"}
            pass_result = subprocess.run(cmd + [str(path / "порция.png"), "--annotation",
                                                str(path / "разметка.png")], capture_output=True,
                                         encoding="utf-8", env=env, check=True)
            payload = json.loads(pass_result.stdout)
            self.assertEqual((payload["total"], len(payload["detections"])), (38, 5))
            self.assertEqual(set(payload["counts"].values()), {1})
            self.assertTrue((path / "разметка.png").is_file())
            save_image(path / "empty.png", render()[0])
            refusal = subprocess.run(cmd + [str(path / "empty.png")], capture_output=True,
                                     encoding="utf-8", env=env)
            self.assertEqual(refusal.returncode, 2, refusal.stderr)
            self.assertFalse(json.loads(refusal.stdout)["ready"])

    def test_gui_photograph_to_confirmed_database(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except (ImportError, RuntimeError) as exc:
            self.skipTest(str(exc))
        except tk.TclError as exc:
            self.skipTest(str(exc))
        from unittest.mock import patch
        from newcoin.ui import Application
        with TemporaryDirectory() as folder:
            path = Path(folder)
            calibrate().save(path / "calibration.npz")
            save_image(path / "порция.png", mixed_frame())
            with patch.dict(os.environ, {"NEWCOIN_SHEETS_ID": "", "NEWCOIN_GOOGLE_CREDENTIALS": ""}):
                app = Application(root, path)
            try:
                root.update()
                app.ledger.add_house("H01", "Север")
                app.refresh_houses()
                app.vhouse.set(next(iter(app.house_codes)))
                app.voperator.set("Тест")
                app.vreceipt.set("К-001")
                with patch("newcoin.ui.filedialog.askopenfilename", return_value=path / "порция.png"):
                    app.open_photo()
                app.analyze()
                root.update()
                self.assertTrue(app.result.ready)
                self.assertIn("38", app.summary.get())
                self.assertEqual(len(app.ledger.entries()), 0)
                self.assertTrue(app.canvas.find_all())
                app.vchecked.set(True)
                app.confirm()
                app.vchecked.set(True)
                app.confirm()
                self.assertEqual(len(app.ledger.entries()), 1)
                self.assertEqual(len(app.ledger.pending()), 1)
            finally:
                app.close()
