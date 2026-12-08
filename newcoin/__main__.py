"""Точки входа настольной кассы и инструментов приёмки."""
import argparse
import json
import math
import os
from pathlib import Path
import sys
import time

from .ledger import Ledger, export_csv


def data_directory():
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "NewcoinCounter" if base else Path.home() / ".local" / "share" / "newcoin-counter"


def report(result):
    return {"ready": bool(result.ready), "counts": result.counts, "total": result.total,
            "issues": list(result.issues),
            "detections": [{"number": int(d.number), "nominal": d.denomination,
                            "area_mm2": round(float(d.area_mm2), 2), "reason": d.reason}
                           for d in result.detections]}


def main():
    parser = argparse.ArgumentParser(description="Касса школьной ярмарки")
    parser.add_argument("--data-dir", type=Path, default=data_directory(), help="локальные данные кассы")
    command = parser.add_subparsers(dest="command")
    command.add_parser("gui", help="открыть настольную кассу")
    analyze = command.add_parser("analyze", help="проверить фото с готовой калибровкой")
    analyze.add_argument("image", type=Path)
    analyze.add_argument("--annotation", type=Path)
    bench = command.add_parser("benchmark", help="замерить обработку готового кадра без GUI и камеры")
    bench.add_argument("image", type=Path)
    bench.add_argument("--runs", type=int, default=100)
    export = command.add_parser("export", help="выгрузить локальный журнал в новую папку")
    export.add_argument("directory", type=Path)
    command.add_parser("sync", help="один цикл отправки и сверки Google Sheets")
    args = parser.parse_args()
    try:
        if args.command in {None, "gui"}:
            import tkinter as tk
            from .ui import Application
            root = tk.Tk()
            Application(root, args.data_dir)
            root.mainloop()
        elif args.command == "export":
            if any((args.directory / name).exists() for name in
                   ("operations.csv", "denominations.csv", "houses.csv")):
                raise ValueError("Выберите папку без существующих CSV.")
            export_csv(Ledger(args.data_dir / "journal.sqlite3"), args.directory)
        elif args.command == "sync":
            from .sync import GoogleSheets, sync_once
            sheets = GoogleSheets.from_environment()
            if sheets is None:
                raise ValueError("Google Sheets выключена. Настройте переменные окружения.")
            print(sync_once(Ledger(args.data_dir / "journal.sqlite3"), sheets))
        else:
            from .io import load_image, save_image
            from .vision import VisionModel
            image = load_image(args.image)
            model = VisionModel.load(args.data_dir / "calibration.npz")
            if args.command == "analyze":
                result = model.analyze(image)
                if args.annotation:
                    save_image(args.annotation, result.annotated)
                print(json.dumps(report(result), ensure_ascii=False))
                return 0 if result.ready else 2
            if not 1 <= args.runs <= 10000:
                raise ValueError("Число прогонов должно быть от 1 до 10000.")
            for _ in range(5):
                if not model.analyze(image).ready:
                    raise ValueError("Профиль и образец должны давать подтверждаемый результат.")
            elapsed = []
            for _ in range(args.runs):
                start = time.perf_counter_ns()
                model.analyze(image)
                elapsed.append((time.perf_counter_ns() - start) / 1_000_000)
            elapsed.sort()
            print(json.dumps({"runs": args.runs, "p50_ms": elapsed[math.ceil(0.50 * len(elapsed)) - 1],
                              "p95_ms": elapsed[math.ceil(0.95 * len(elapsed)) - 1], "max_ms": max(elapsed)}))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
