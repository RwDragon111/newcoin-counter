"""Локальный журнал и очередь отправки."""
import csv
import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

DENOMS = (1, 2, 5, 10, 20)
DIRECTIONS = {"приход", "выдача"}
STATUSES = {
    "queued": "В очереди", "attempting": "Отправляется", "sent": "Синхронизировано",
    "unknown": "Проверяем исход", "review": "Требует сверки",
}
KEY = re.compile(r"[A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9._/-]{0,63}")


def identifier(value):
    value = value.strip()
    if not KEY.fullmatch(value):
        raise ValueError("ID должен начинаться с буквы или цифры, максимум 64 знака. Без пробелов.")
    return value.upper()


def counts_tuple(values):
    result = tuple(values)
    if len(result) != len(DENOMS) or any(type(n) is not int or not 0 <= n <= 100000 for n in result):
        raise ValueError("Укажите целое неотрицательное количество для каждого номинала.")
    if not any(result):
        raise ValueError("Пустую порцию нельзя записать.")
    return result


class Ledger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS houses (
                    house_id TEXT PRIMARY KEY, name TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS entries (
                    entry_id TEXT PRIMARY KEY, recorded_at TEXT NOT NULL,
                    receipt TEXT NOT NULL, portion INTEGER NOT NULL,
                    house_id TEXT NOT NULL REFERENCES houses(house_id),
                    direction TEXT NOT NULL CHECK(direction IN ('приход','выдача')),
                    quantities TEXT NOT NULL, method TEXT NOT NULL,
                    operator TEXT NOT NULL, note TEXT NOT NULL,
                    calibration TEXT NOT NULL, reverses TEXT UNIQUE REFERENCES entries(entry_id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS unique_portion ON entries(receipt, portion)
                    WHERE reverses IS NULL;
                CREATE TABLE IF NOT EXISTS outbox (
                    entry_id TEXT PRIMARY KEY REFERENCES entries(entry_id),
                    status TEXT NOT NULL DEFAULT 'queued', message TEXT NOT NULL DEFAULT ''
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def add_house(self, house_id, name):
        house_id, name = identifier(house_id), name.strip()
        if not 0 < len(name) <= 120:
            raise ValueError("Введите название дома до 120 знаков.")
        with self.connect() as db:
            existing = db.execute("SELECT name FROM houses WHERE house_id=?", (house_id,)).fetchone()
            if existing and existing["name"] != name:
                raise ValueError("Этот ID уже принадлежит другому дому.")
            db.execute("INSERT OR IGNORE INTO houses VALUES (?,?)", (house_id, name))
        return house_id

    def houses(self):
        with self.connect() as db:
            return [tuple(row) for row in db.execute("SELECT house_id,name FROM houses ORDER BY name")]

    def _insert(self, db, receipt, portion, house, direction, quantities, method, operator, note,
                calibration="", reverses=None):
        entry_id = str(uuid.uuid4())
        recorded_at = datetime.now().astimezone().isoformat(timespec="seconds")
        db.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (entry_id, recorded_at, receipt, portion, house, direction,
                    json.dumps(quantities), method, operator, note, calibration, reverses))
        db.execute("INSERT INTO outbox(entry_id) VALUES (?)", (entry_id,))
        return entry_id

    def confirm(self, receipt, portion, house, direction, counts, operator, method, note="", calibration=""):
        receipt, house = identifier(receipt), identifier(house)
        counts, operator, note = counts_tuple(counts), operator.strip(), note.strip()
        if type(portion) is not int or not 1 <= portion <= 100000:
            raise ValueError("Введите номер порции от 1 до 100000.")
        if direction not in DIRECTIONS or not operator or len(operator) > 120:
            raise ValueError("Проверьте направление и имя кассира.")
        if method not in {"камера", "вручную"} or (method == "вручную" and not note):
            raise ValueError("Укажите причину ручного пересчёта.")
        if method == "камера" and not calibration:
            raise ValueError("Для результата камеры нужна версия калибровки.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM houses WHERE house_id=?", (house,)).fetchone():
                raise ValueError("Сначала добавьте торговый дом в справочник.")
            original = db.execute(
                "SELECT * FROM entries WHERE receipt=? AND portion=? AND reverses IS NULL",
                (receipt, portion),
            ).fetchone()
            if original:
                if (original["house_id"], original["direction"], tuple(json.loads(original["quantities"]))) != (
                    house, direction, counts
                ):
                    raise ValueError("Номер квитанции и порции занят другой записью. Проверьте журнал.")
                return original["entry_id"], False
            first = db.execute(
                "SELECT house_id,direction FROM entries WHERE receipt=? AND reverses IS NULL LIMIT 1",
                (receipt,),
            ).fetchone()
            if first and tuple(first) != (house, direction):
                raise ValueError("Другие порции этой квитанции относятся к другому дому или направлению.")
            return self._insert(db, receipt, portion, house, direction, counts, method, operator, note,
                                calibration), True

    def reverse(self, entry_id, operator, note):
        operator, note = operator.strip(), note.strip()
        if not operator or not note:
            raise ValueError("Укажите кассира и причину сторно.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            original = db.execute("SELECT * FROM entries WHERE entry_id=? AND reverses IS NULL",
                                  (entry_id,)).fetchone()
            if original is None:
                raise ValueError("Выберите исходную запись.")
            existing = db.execute("SELECT entry_id FROM entries WHERE reverses=?", (entry_id,)).fetchone()
            if existing:
                return existing["entry_id"], False
            return self._insert(db, original["receipt"], original["portion"], original["house_id"],
                                original["direction"], json.loads(original["quantities"]), "сторно",
                                operator, note, original["calibration"], entry_id), True

    def entries(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute("""
                SELECT e.*, o.status, o.message FROM entries e JOIN outbox o USING(entry_id)
                ORDER BY e.rowid
            """)]

    def pending(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute("""
                SELECT e.*, o.status FROM entries e JOIN outbox o USING(entry_id)
                WHERE o.status IN ('queued','attempting','unknown') ORDER BY e.rowid
            """)]

    def mark(self, entry_id, status, message=""):
        with self.connect() as db:
            db.execute("UPDATE outbox SET status=?,message=? WHERE entry_id=?", (status, message, entry_id))

    def backup(self, path):
        path = Path(path)
        if path.resolve() == self.path.resolve() or path.exists():
            raise ValueError("Выберите новый файл для резервной копии.")
        with self.connect() as source:
            destination = sqlite3.connect(path)
            try:
                source.backup(destination)
            finally:
                destination.close()


def signed_counts(entry):
    counts = json.loads(entry["quantities"])
    return [(-1 if entry["reverses"] else 1) * n for n in counts]


def total(counts):
    return sum(d * n for d, n in zip(DENOMS, counts))


def export_csv(ledger, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    summaries = {house: [name, 0, 0] for house, name in ledger.houses()}
    operation_rows, count_rows = [], []
    for entry in ledger.entries():
        counts = signed_counts(entry)
        operation_rows.append([entry[key] for key in ("entry_id", "recorded_at", "receipt", "portion",
                              "house_id", "direction", "method", "reverses")]
                              + [sum(counts), total(counts)])
        count_rows.extend([entry["entry_id"], d, n] for d, n in zip(DENOMS, counts))
        summaries[entry["house_id"]][1 if entry["direction"] == "приход" else 2] += total(counts)

    def write(name, headers, rows):
        with (directory / name).open("w", newline="", encoding="utf-8-sig") as target:
            writer = csv.writer(target)
            writer.writerow(headers)
            writer.writerows(rows)

    write("operations.csv", ("entry_id", "time", "receipt", "portion", "house_id", "direction",
          "method", "reverses", "count", "total"), operation_rows)
    write("denominations.csv", ("entry_id", "denomination", "quantity"), count_rows)
    def spreadsheet_text(value):
        return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value

    write("houses.csv", ("house_id", "name", "revenue", "payroll"),
          ([key, spreadsheet_text(name), revenue, payroll]
           for key, (name, revenue, payroll) in summaries.items()))
