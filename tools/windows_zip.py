"""Build a deterministic organizer ZIP without scanning the operator's data folder."""
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = 'Запустить Ньюкоины.cmd'
# Deliberately explicit: the same directory may contain OAuth JSON, a real shift DB or private keys.
FILES = [LAUNCHER, 'README.md', 'server.js', 'package.json'] + [
    'app/' + name for name in (
        'account.js', 'app.js', 'bench.html', 'camera.js', 'counter.py', 'demo.py',
        'favicon.svg', 'field.js', 'google_link.py', 'handheld_mat.py', 'index.html',
        'join.html', 'join.js', 'ledger.py', 'local_cert.py', 'mac_wifi.mjs', 'mat_spec.json',
        'mats/Newcoins-A3-Wide-Print-on-2xA4.pdf', 'mats/Newcoins-Scan-Mat-A3-Wide.pdf',
        'mats/Newcoins-Scan-Mat-A4-Wide.pdf', 'phone.css', 'phone.html', 'phone.js', 'phone.py',
        'plate.html', 'requirements.txt', 'sheets.example.json', 'sheets.py', 'style.css',
        'vision.py', 'win_start.mjs', 'Подключение таблицы.txt',
    )
]


def build(output, root=ROOT):
    root = root.resolve()
    files = []
    for name in FILES:
        path = root / name
        if not path.is_file() or path.resolve() != path or path.is_symlink():
            raise ValueError(f'Нужен обычный файл проекта: {name}')
        data = path.read_bytes()
        if name == LAUNCHER:
            data = data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        files.append((name, data))
    with ZipFile(output, 'w') as archive:
        for name, data in files:
            item = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            item.create_system = 3
            item.external_attr = 0o100644 << 16
            archive.writestr(item, data, compress_type=ZIP_DEFLATED, compresslevel=9)


if __name__ == '__main__':
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'Newcoins-Windows.zip'
    if output.suffix.lower() != '.zip':
        sys.exit('Задайте имя файла с расширением .zip')
    build(output)
    print(output)
