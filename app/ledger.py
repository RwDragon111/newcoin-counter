"""Per-event outbox. Only the explicit confirm and retry actions dispatch records."""
import json
import secrets
from pathlib import Path
import sqlite3
from contextlib import closing
from threading import Lock
from sheets import SheetWriter, DEVICE_ALPHABET
from uuid import UUID

BASE=Path(__file__).resolve().parent
LOCK=Lock()


class Ledger:
    def __init__(self, settings=None, path=None, deliver=None):
        self.path=path or BASE/'pending.sqlite3'
        config=BASE/'sheets.local.json'
        if settings is None:
            settings=json.loads(config.read_text('utf-8-sig')) if config.exists() else {}
        self.config=settings
        if not deliver and settings.get('enabled') is True:
            try:
                deliver=SheetWriter(settings)
            except (KeyError,ImportError,OSError,TypeError,ValueError):
                print('Проверьте параметры Google Sheets и файл ключа. Включён локальный режим.')
        self.deliver=deliver
        self.enabled=bool(deliver and settings.get('event') and settings.get('houses'))

        self.check_header = self.enabled and isinstance(deliver, SheetWriter)

    def info(self):
        if self.check_header:
            try:
                self.config['third_column'] = self.deliver.third_column()
                self.check_header = False
            except Exception:
                # A transient header failure must never imply a default write column.
                self.config['third_column'] = None
        third = bool(self.config.get('third_column')) and self.enabled

        return dict(enabled=self.enabled,event=self.config.get('event',''),
                    houses=[str(n) for n in self.config.get('houses',[])],
                    turns=[1,2,3] if third else [1,2],
                    thirdError=('Не удалось проверить заголовок третьей инкассации.' if self.check_header
                                else '' if third else 'Для 3-й нужен один столбец «Третья инкассация».'))

    def register_device(self, name):
        """An approval snapshot. Session labels and phone credentials stay in Node."""
        if not isinstance(name,str) or len(name)>32:
            raise ValueError('Проверьте имя телефона.')
        with LOCK,closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS devices(tag TEXT PRIMARY KEY COLLATE NOCASE, name TEXT NOT NULL)')
            for _ in range(12):
                tag=''.join(secrets.choice(DEVICE_ALPHABET) for _ in range(8))
                if db.execute('INSERT OR IGNORE INTO devices VALUES (?,?)',(tag,name.strip())).rowcount:
                    return tag
            raise ValueError('Не удалось назначить ID устройства. Повторите подтверждение.')

    def lookup_device(self, tag):
        if not isinstance(tag,str) or not tag.isascii():
            return None
        tag=tag.strip().upper()
        if len(tag)!=8 or any(c not in DEVICE_ALPHABET for c in tag) or not self.path.exists():
            return None
        with LOCK,closing(sqlite3.connect(self.path)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='devices'").fetchone():
                return None
            row=db.execute('SELECT name FROM devices WHERE tag=?',(tag,)).fetchone()
            return row[0] if row else None

    def submit(self, entry, *, device=None):
        if not self.enabled:
            return {'status':'offline'}
        info=self.info()
        ident=str(UUID(entry['id']))
        house=str(entry['house'])
        turn=entry['turn']
        counts=entry['counts']
        if (entry['event']!=info['event'] or house not in info['houses'] or type(turn) is not int or turn not in info['turns']
            or len(counts)!=5 or any(type(n)!=int or not 0<=n<=10000 for n in counts)):
            raise ValueError('Проверьте дом, событие и инкассацию.')
        total=sum(n*v for n,v in zip(counts,[1,2,5,10,20]))
        if not total or total!=entry['total']:
            raise ValueError('Проверьте сумму.')
        row=dict(id=ident,house=house,turn=turn,counts=counts,total=total,
                 event=info['event'],date=entry['date'])
        body=json.dumps(row,sort_keys=True,ensure_ascii=False)
        with LOCK,closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, event TEXT, house TEXT, turn INTEGER, body TEXT, state TEXT, UNIQUE(event,house,turn))')
            # Do not change the original JSON equality check or migrate old receipts.
            db.execute('CREATE TABLE IF NOT EXISTS order_devices(receipt TEXT PRIMARY KEY, tag TEXT NOT NULL)')
            inserted=db.execute('INSERT OR IGNORE INTO orders VALUES (?,?,?,?,?,?)',
                                (ident,row['event'],house,turn,body,'pending')).rowcount
            if inserted and device is not None:
                saved=db.execute('INSERT INTO order_devices SELECT ?,tag FROM devices WHERE tag=?',
                                 (ident,device)).rowcount
                if not saved:
                    raise ValueError('Сначала подтвердите телефон на ноутбуке.')
            db.commit()
            found=db.execute('SELECT body,state FROM orders WHERE id=?',(ident,)).fetchone()
            if not found or found[0]!=body:
                return {'status':'duplicate'}
            if found[1] in ('sent','conflict'):
                return {'status':found[1]}
            snapshot=db.execute('SELECT tag FROM order_devices WHERE receipt=?',(ident,)).fetchone()
            if snapshot:
                row['device']=snapshot[0]
            try:
                reply=self.deliver(row)
                status=reply.get('status','pending') if reply.get('id')==ident else 'pending'
                if status not in ['sent','conflict']:
                    status='pending'
            except Exception:
                status='pending'
            db.execute('UPDATE orders SET state=? WHERE id=?',(status,ident))
            return {'status':status}
