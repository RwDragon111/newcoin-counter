"""Однопользовательская касса в браузере на loopback-интерфейсе."""
import argparse
import base64
import binascii
import copy
import hashlib
import io
import json
import secrets
import sqlite3
import sys
import tempfile
import threading
import webbrowser
import zipfile
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import cv2
import numpy as np

from .__main__ import data_directory, report
from .ledger import DENOMS, Ledger, export_csv, identifier, signed_counts, total
from .sync import GoogleSheets, sync_once
from .row import RowModel
from .vision import VisionModel

STATIC = Path(__file__).with_name("static")
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/static/style.css": ("style.css", "text/css; charset=utf-8")}
MAX_BODY = 24 * 1024 * 1024


def picture(payload):
    header, sep, encoded = payload.partition(",")
    if not sep or header not in {"data:image/png;base64", "data:image/jpeg;base64"}:
        raise ValueError("Нужен снимок JPEG или PNG.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except binascii.Error as exc:
        raise ValueError("Некорректный файл изображения.") from exc
    if not raw:
        raise ValueError("Пустое изображение.")
    frame = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if frame is None or frame.shape[0] * frame.shape[1] > 20_000_000:
        raise ValueError("Изображение повреждено или превышает 20 мегапикселей.")
    return frame


def annotation(frame):
    success, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not success:
        raise ValueError("Ошибка подготовки разметки.")
    return "data:image/jpeg;base64," + base64.b64encode(encoded).decode("ascii")


class Station:
    def __init__(self, directory):
        self.ledger = Ledger(Path(directory) / "journal.sqlite3")
        self.manual_path = Path(directory) / "calibration.npz"
        self.row_path = Path(directory) / "calibration-row.npz"
        self.proposal = None
        self.profile = max((path for path in (self.manual_path, self.row_path) if path.exists()),
                           key=lambda path: path.stat().st_mtime_ns, default=self.manual_path)
        self.model = None
        self.profile_error = ""
        if self.profile.exists():
            try:
                loader = RowModel if self.profile == self.row_path else VisionModel
                self.model = loader.load(self.profile)
            except (ValueError, OSError) as exc:
                self.profile_error = str(exc)
        self.revision = self.profile_hash()
        self.lock = threading.Lock()
        self.scans = OrderedDict()
        self.stop = threading.Event()
        self.sync_message = "Google Sheets выключена"
        try:
            sheets = GoogleSheets.from_environment()
        except ValueError as exc:
            self.sync_message = str(exc)
            sheets = None
        if sheets is not None:
            self.sync_message = "Синхронизация включена"
            threading.Thread(target=self.sync, args=(sheets,), daemon=True).start()

    def sync(self, sheets):
        while not self.stop.is_set():
            try:
                self.sync_message = sync_once(self.ledger, sheets)
            except Exception:
                self.sync_message = "Связь с таблицей временно недоступна"
            self.stop.wait(12)

    def profile_hash(self):
        return hashlib.sha256(self.profile.read_bytes()).hexdigest()[:16] if self.profile.exists() else ""

    def state(self):
        with self.lock:
            model = self.model
            profile = ({"calibrated": model.calibrated, "summary": model.calibration_summary(),
                        "mode": "row" if isinstance(model, RowModel) else "manual"}
                       if model else None)
        entries = [{**entry, "total": total(signed_counts(entry))}
                   for entry in reversed(self.ledger.entries())]
        return {"houses": self.ledger.houses(), "entries": entries, "profile": profile,
                "profile_error": self.profile_error, "sync": self.sync_message}

    def post(self, action, p):
        if action == "house":
            self.ledger.add_house(p["code"], p["name"])
            return {}
        if action == "reverse":
            key, created = self.ledger.reverse(p["entry_id"], p["operator"], p["note"])
            return {"entry_id": key, "created": created}
        if action not in {"analyze", "field", "sample", "confirm", "row-preview", "row-save"}:
            raise ValueError("Неизвестная операция.")
        if not self.lock.acquire(blocking=False):
            raise BlockingIOError("Касса обрабатывает предыдущий запрос. Повторите после завершения.")
        try:
            if action == "confirm":
                return self.confirm(p)
            if action == "row-save":
                if not self.proposal or p["token"] != self.proposal[0]:
                    raise ValueError("Предпросмотр устарел. Снимите и проверьте весь ряд ещё раз.")
                return self.save_profile(self.proposal[1], self.row_path)
            if action == "row-preview":
                self.proposal = None
                previous = None
                if p.get("flip") is True:
                    if not isinstance(self.model, RowModel):
                        raise ValueError("Сначала сохраните первый ряд.")
                    previous = self.model
                candidate, marked = RowModel.propose(picture(p["image"]), previous)
                token = secrets.token_urlsafe(24)
                reply = {"token": token, "annotation": annotation(marked)}
                self.proposal = token, candidate
                return reply
            if action != "field" and self.model is None:
                raise ValueError("Сначала сохраните калибровку пустого поля.")
            frame = picture(p["image"])
            if action == "analyze":
                result = self.model.analyze(frame)
                reply = report(result)
                reply["annotation"] = annotation(result.annotated)
                if isinstance(self.model, RowModel):
                    for detection in reply["detections"]:
                        detection["area_px2"] = detection.pop("area_mm2")
                reply["scan_id"] = ""
                if result.ready:
                    token = secrets.token_urlsafe(20)
                    self.scans[token] = ([result.counts.get(d, 0) for d in DENOMS], None)
                    if len(self.scans) > 64:
                        self.scans.popitem(last=False)
                    reply["scan_id"] = token
                return reply
            if action == "field":
                model = VisionModel.create(frame, p["points"], float(p["width"]), float(p["height"]))
            else:
                if isinstance(self.model, RowModel):
                    raise ValueError("Для ручной настройки сначала сохраните пустое поле с четырьмя углами.")
                model = copy.deepcopy(self.model)
                model.add_sample(frame, int(p["denom"]), p["side"], float(p["x"]), float(p["y"]))
            return self.save_profile(model, self.manual_path)
        finally:
            self.lock.release()

    def save_profile(self, model, path):
        model.save(path)
        self.model = model
        self.profile = path
        self.revision = self.profile_hash()
        self.profile_error = ""
        self.proposal = None
        self.scans.clear()
        return {}

    def confirm(self, p):
        if p["checked"] is not True:
            raise ValueError("Сверьте порцию и подтвердите сумму.")
        method = p["method"]
        counts = p["counts"]
        scan_id = p.get("scan_id")
        portion_key = identifier(p["receipt"]), p["portion"]
        if method == "камера":
            if scan_id not in self.scans:
                raise ValueError("Снимок устарел. Выполните подсчёт ещё раз.")
            expected, used = self.scans[scan_id]
            if expected != counts or (used is not None and used != portion_key):
                raise ValueError("Результат или номер порции изменился. Проверьте кадр.")
        entry_id, created = self.ledger.confirm(
            *portion_key, p["house"], p["direction"], counts, p["operator"], method,
            p.get("note", ""), self.revision if method == "камера" else "",
        )
        if method == "камера":
            self.scans[scan_id] = (counts, portion_key)
        return {"entry_id": entry_id, "created": created}

    def export(self):
        target = io.BytesIO()
        with tempfile.TemporaryDirectory() as folder:
            export_csv(self.ledger, folder)
            with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
                for path in sorted(Path(folder).glob("*.csv")):
                    archive.write(path, path.name)
        return target.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, body, content_type, download=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
                         "frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        if download:
            self.send_header("Content-Disposition", 'attachment; filename="newcoin-csv.zip"')
        self.end_headers()
        self.wfile.write(body)

    def json(self, status, data):
        self.send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def local(self):
        port = self.server.server_port
        return self.headers.get("Host") in {f"localhost:{port}", f"127.0.0.1:{port}"}

    def do_GET(self):
        if not self.local():
            return self.json(403, {"error": "Откройте локальный адрес кассы."})
        path = urlsplit(self.path).path
        if path in ASSETS:
            name, mime = ASSETS[path]
            return self.send(200, (STATIC / name).read_bytes(), mime)
        if path == "/api/state":
            return self.json(200, self.server.station.state())
        if path == "/api/export":
            return self.send(200, self.server.station.export(), "application/zip", True)
        return self.json(404, {"error": "Страница не найдена."})

    def do_POST(self):
        origin = self.headers.get("Origin")
        if (not self.local() or self.headers.get("X-Newcoin") != "1"
                or (origin and origin != "http://" + self.headers["Host"])):
            return self.json(403, {"error": "Запрос должен идти из окна локальной кассы."})
        if self.headers.get_content_type() != "application/json" or not self.path.startswith("/api/"):
            return self.json(400, {"error": "Ожидался JSON."})
        try:
            length = int(self.headers.get("Content-Length", "-1"))
            if not 0 < length <= MAX_BODY:
                return self.json(413, {"error": "Слишком большой запрос или пустой кадр."})
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("Ожидался объект.")
            result = self.server.station.post(self.path[5:], payload)
        except BlockingIOError as exc:
            return self.json(409, {"error": str(exc)})
        except (KeyError, TypeError, AttributeError, OverflowError, cv2.error):
            return self.json(400, {"error": "Проверьте поля запроса и формат снимка."})
        except ValueError as exc:
            return self.json(400, {"error": str(exc)})
        except (sqlite3.Error, OSError):
            return self.json(500, {"error": "Не удалось записать или прочитать локальные данные. Проверьте журнал."})
        return self.json(200, result)


def main():
    parser = argparse.ArgumentParser(description="Касса ньюкоинов в локальном браузере")
    parser.add_argument("--data-dir", type=Path, default=data_directory())
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.station = Station(args.data_dir)
            url = f"http://127.0.0.1:{server.server_port}/"
            print(url, flush=True)
            if not args.no_browser:
                threading.Timer(0.25, webbrowser.open, args=(url,)).start()
            try:
                server.serve_forever()
            finally:
                server.station.stop.set()
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        print(f"Не удалось открыть кассу: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
