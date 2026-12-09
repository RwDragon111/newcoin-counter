"""First-run bootstrap. Requires only the Python standard library."""
from pathlib import Path
import os
import subprocess
import sys
import venv


def main():
    root = Path(__file__).resolve().parent
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        print("Создаём окружение кассы…", flush=True)
        venv.EnvBuilder(with_pip=True).create(root / ".venv")
    check = subprocess.run([str(python), "-c", "import cv2, numpy"], cwd=root, capture_output=True)
    if check.returncode:
        print("Устанавливаем зависимости для первого запуска…", flush=True)
        subprocess.run([str(python), "-m", "pip", "install", "-r", "requirements.txt"], cwd=root, check=True)
    if sys.argv[1:] == ["--check"]:
        return subprocess.call([str(python), "-c",
            "from newcoin.web import STATIC; import sys; "
            "sys.exit(not all((STATIC / p).is_file() for p in ('index.html','style.css','app.js')))"], cwd=root)
    return subprocess.call([str(python), "-m", "newcoin.web", *sys.argv[1:]], cwd=root)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Ошибка подготовки кассы: {exc}", file=sys.stderr)
        raise SystemExit(1)
