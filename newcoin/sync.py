"""Необязательная отправка в один утверждённый файл Google Sheets."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
from urllib.parse import quote

from .ledger import signed_counts, total

AUTO = "Автооперации"
MANUAL = "Ручные операции"
HEADERS = ("ID записи", "Время", "Квитанция", "Порция", "Дом", "Направление",
           "1", "2", "5", "10", "20", "Монет", "Итог", "Способ", "Подтверждено", "Сторно ID")


def sheet_row(entry):
    quantities = signed_counts(entry)
    return [entry["entry_id"], entry["recorded_at"], entry["receipt"], entry["portion"],
            entry["house_id"], entry["direction"], *quantities, sum(quantities), total(quantities),
            entry["method"], True, entry["reverses"] or ""]


class SyncError(Exception):
    """Ошибка чтения или достоверный отказ перед записью."""


class UnknownAppend(Exception):
    """Ответ не позволяет подтвердить исход изменения."""


class GoogleSheets:
    def __init__(self, file_id, session):
        if not re.fullmatch(r"[A-Za-z0-9_-]{15,}", file_id):
            raise ValueError("Укажите ID целевой Google Таблицы.")
        self.base = f"https://sheets.googleapis.com/v4/spreadsheets/{file_id}/values/"
        self.session = session

    @classmethod
    def from_environment(cls):
        file_id = os.environ.get("NEWCOIN_SHEETS_ID")
        credential_path = os.environ.get("NEWCOIN_GOOGLE_CREDENTIALS")
        if not file_id and not credential_path:
            return None
        if not file_id or not credential_path:
            raise ValueError("Укажите обе настройки Google Sheets или снимите обе.")
        try:
            import google.auth
            from google.auth.transport.requests import AuthorizedSession
            credentials, _ = google.auth.load_credentials_from_file(
                credential_path, scopes=["https://www.googleapis.com/auth/spreadsheets"]
            )
        except Exception as exc:
            raise ValueError("Не удалось открыть файл полномочий Google. Проверьте настройки.") from exc
        return cls(file_id, AuthorizedSession(credentials))

    def url(self, sheet):
        return self.base + quote(f"'{sheet}'!A:P", safe="")

    def read(self, sheet):
        try:
            response = self.session.get(self.url(sheet), timeout=12,
                                        params={"valueRenderOption": "UNFORMATTED_VALUE"})
            if response.status_code != 200:
                raise SyncError(f"Google Sheets: чтение вернуло HTTP {response.status_code}.")
            rows = response.json().get("values", [])
        except SyncError:
            raise
        except Exception as exc:
            raise SyncError("Не удалось прочитать Google Таблицу. Проверьте связь.") from exc
        if not rows or tuple(str(v) for v in rows[0]) != HEADERS:
            raise SyncError(f"Проверьте заголовки листа «{sheet}» в A1:P1.")
        return rows[1:]

    def append(self, row):
        try:
            response = self.session.post(
                self.url(AUTO) + ":append", timeout=12,
                params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS",
                        "includeValuesInResponse": "true", "responseValueRenderOption": "UNFORMATTED_VALUE"},
                json={"majorDimension": "ROWS", "values": [row]},
            )
            if response.status_code in {400, 401, 403, 404, 429}:
                raise SyncError(f"Google Sheets отклонила запись, HTTP {response.status_code}.")
            if response.status_code != 200:
                raise UnknownAppend()
            updates = response.json().get("updates", {})
            values = updates.get("updatedData", {}).get("values", [])
            if not updates.get("updatedRange") or updates.get("updatedRows") != 1 or not values:
                raise UnknownAppend()
            if list(values[0]) + [""] * max(0, len(row) - len(values[0])) != row:
                raise UnknownAppend()
        except (SyncError, UnknownAppend):
            raise
        except Exception as exc:
            raise UnknownAppend() from exc


@contextmanager
def sender_lock(database_path):
    """Системная блокировка освобождается и при аварийном завершении."""
    lock_path = Path(str(database_path) + ".sender-lock")
    with lock_path.open("a+b") as handle:
        handle.seek(0, 2)
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def matches(row, other):
    other = list(other) + [""] * max(0, 16 - len(other))
    if str(other[0]).strip() == row[0]:
        return True
    if row[15]:
        return str(other[15]).strip() == row[15]
    return (not other[15] and str(other[2]).strip().upper() == row[2]
            and str(other[3]).strip() == str(row[3]))


def sync_once(ledger, sheets):
    """Возвращает состояние цикла, пригодное для вывода без секретов."""
    with sender_lock(ledger.path) as locked:
        if not locked:
            return "У этой базы уже есть отправитель."
        pending = ledger.pending()
        if not pending:
            return "Очередь отправки пуста."
        try:
            auto, manual = sheets.read(AUTO), sheets.read(MANUAL)
        except SyncError as exc:
            return str(exc)
        unresolved = 0
        for entry in pending:
            row = sheet_row(entry)
            entry_id, status = entry["entry_id"], entry["status"]
            matching_auto = [r for r in auto if matches(row, r)]
            matching_manual = [r for r in manual if matches(row, r)]
            if (not matching_manual and len(matching_auto) == 1
                    and list(matching_auto[0]) + [""] * max(0, 16 - len(matching_auto[0])) == row):
                ledger.mark(entry_id, "sent")
                continue
            if matching_auto or matching_manual:
                ledger.mark(entry_id, "review", "Совпадение или конфликт в журналах. Проверьте квитанцию.")
                continue
            if status in {"attempting", "unknown"}:
                ledger.mark(entry_id, "unknown", "Ответ потерян. Повторяем чтение, запись не дублируем.")
                unresolved += 1
                continue
            if entry["reverses"] and not any(r and r[0] == entry["reverses"] for r in auto):
                ledger.mark(entry_id, "queued", "Дождитесь синхронизации исходной записи.")
                unresolved += 1
                continue
            ledger.mark(entry_id, "attempting")
            try:
                sheets.append(row)
            except SyncError as exc:
                ledger.mark(entry_id, "queued", str(exc))
                return str(exc)
            except UnknownAppend:
                ledger.mark(entry_id, "unknown", "Нет подтверждения от Google. Проверяем ID.")
                return "Исход отправки неизвестен. Идёт сверка по ID."
            ledger.mark(entry_id, "sent")
            auto.append(row)
        return (f"Ожидают сверки или исходной строки: {unresolved}."
                if unresolved else "Сверка очереди завершена. Проверьте статусы в журнале.")
