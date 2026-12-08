"""Настольный интерфейс кассира."""
import hashlib
from pathlib import Path
import queue
import sqlite3
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import cv2

from .camera import Camera
from .io import load_image, save_image
from .ledger import DENOMS, STATUSES, Ledger, counts_tuple, export_csv, identifier, signed_counts, total
from .sync import GoogleSheets, sync_once
from .vision import VisionModel


class Application:
    def __init__(self, root, data_dir):
        self.root = root
        self.data = Path(data_dir)
        self.ledger = Ledger(self.data / "journal.sqlite3")
        self.profile = self.data / "calibration.npz"
        self.model = None
        self.camera = None
        self.preview = False
        self.frame = None
        self.display_frame = None
        self.points = []
        self.sample_target = None
        self.result = None
        self.counted_frame = None
        self.saved_frame = None
        self.saved_portion = None
        self.sync_messages = queue.Queue()
        self.sync_stop = threading.Event()
        self.sync_status = tk.StringVar(value="Google Sheets выключена. Данные сохраняются локально.")
        self.status = tk.StringVar(value="Откройте камеру или снимок. Для автоматического подсчёта нужна калибровка.")
        self.summary = tk.StringVar()
        self.vcamera = tk.StringVar(value="0")
        self.vreceipt = tk.StringVar()
        self.vportion = tk.StringVar(value="1")
        self.vhouse = tk.StringVar()
        self.voperator = tk.StringVar()
        self.vdirection = tk.StringVar(value="приход")
        self.vmethod = tk.StringVar(value="камера")
        self.vnote = tk.StringVar()
        self.vchecked = tk.BooleanVar()
        self.vwidth = tk.StringVar()
        self.vheight = tk.StringVar()
        self.vdenom = tk.StringVar(value="1")
        self.vside = tk.StringVar(value="лицо")
        self.vcounts = [tk.StringVar(value="0") for _ in DENOMS]
        self.house_codes = {}

        root.title("Ньюкоины — касса ярмарки")
        root.geometry("1190x780")
        root.minsize(960, 690)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.configure("Total.TLabel", font=("Segoe UI", 16, "bold"))
        style.configure("Status.TLabel", padding=(8, 4))
        controls = ttk.Frame(root, padding=(9, 8))
        controls.pack(fill="x")
        ttk.Label(controls, text="Камера №").pack(side="left")
        ttk.Entry(controls, width=4, textvariable=self.vcamera).pack(side="left", padx=3)
        self.button(controls, "Открыть камеру", self.open_camera, side="left")
        self.button(controls, "Снять кадр", self.capture, side="left")
        self.button(controls, "Открыть фото…", self.open_photo, side="left")
        self.button(controls, "Сохранить показанный кадр…", self.save_photo, side="left")
        ttk.Label(root, textvariable=self.status, style="Status.TLabel", wraplength=1050).pack(fill="x")

        body = ttk.PanedWindow(root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=9)
        self.canvas = tk.Canvas(body, background="#252b31", highlightthickness=0, width=665, height=550)
        body.add(self.canvas, weight=3)
        self.canvas.bind("<Button-1>", self.on_canvas)
        self.canvas.bind("<Configure>", lambda _: self.render())
        self.tabs = ttk.Notebook(body, width=435)
        body.add(self.tabs, weight=2)
        self.cash = ttk.Frame(self.tabs, padding=10)
        self.calibrate = ttk.Frame(self.tabs, padding=10)
        self.journal = ttk.Frame(self.tabs, padding=10)
        self.tabs.add(self.cash, text="Касса")
        self.tabs.add(self.calibrate, text="Калибровка")
        self.tabs.add(self.journal, text="Журнал")
        self.build_cash()
        self.build_calibration()
        self.build_journal()
        ttk.Label(root, textvariable=self.sync_status, style="Status.TLabel", wraplength=1050).pack(fill="x")
        if self.profile.exists():
            try:
                self.model = VisionModel.load(self.profile)
            except Exception:
                self.status.set("Калибровка повреждена. Выполните её заново.")
        self.refresh_calibration()
        self.refresh_houses()
        self.refresh_journal()
        self.start_sync()
        self.tick()

    def button(self, parent, text, handler, side=None):
        button = ttk.Button(parent, text=text, command=lambda: self.safe(handler))
        if side:
            button.pack(side=side, padx=3, pady=2)
        return button

    def safe(self, handler):
        try:
            return handler()
        except (OSError, ValueError, sqlite3.Error, cv2.error) as exc:
            self.status.set(str(exc))
            messagebox.showerror("Ньюкоины", str(exc), parent=self.root)

    def field(self, parent, row, label, var, values=None, width=24):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=4)
        widget = (ttk.Combobox(parent, width=width, textvariable=var, state="readonly", values=values)
                  if values is not None else ttk.Entry(parent, width=width, textvariable=var))
        widget.grid(row=row, column=1, sticky="ew", pady=4)
        return widget

    def build_cash(self):
        box = self.cash
        box.columnconfigure(1, weight=1)
        self.field(box, 0, "Кассир", self.voperator)
        self.house_combo = self.field(box, 1, "Торговый дом", self.vhouse, ())
        self.button(box, "Добавить дом", self.add_house).grid(row=2, column=1, sticky="e")
        self.field(box, 3, "Направление", self.vdirection, ("приход", "выдача"))
        self.field(box, 4, "Номер квитанции", self.vreceipt)
        self.field(box, 5, "Номер порции", self.vportion)
        mode = self.field(box, 6, "Подсчёт", self.vmethod, ("камера", "вручную"))
        mode.bind("<<ComboboxSelected>>", lambda _: self.update_mode())
        self.field(box, 7, "Причина ручного ввода", self.vnote)
        counts_frame = ttk.Frame(box)
        counts_frame.grid(row=8, column=0, columnspan=2, pady=7)
        self.count_fields = []
        for col, (denom, var) in enumerate(zip(DENOMS, self.vcounts)):
            ttk.Label(counts_frame, text=str(denom)).grid(row=0, column=col)
            widget = ttk.Entry(counts_frame, width=5, textvariable=var)
            widget.grid(row=1, column=col, padx=2)
            self.count_fields.append(widget)
            var.trace_add("write", lambda *_: self.update_total())
        ttk.Label(box, textvariable=self.summary, style="Total.TLabel").grid(
            row=9, column=0, columnspan=2, sticky="w")
        self.button(box, "Посчитать", self.analyze).grid(row=10, column=0, columnspan=2, sticky="ew", pady=6)
        ttk.Checkbutton(box, text="Сверил дом, порцию, количество и сумму",
                        variable=self.vchecked).grid(row=11, column=0, columnspan=2, sticky="w")
        ttk.Label(box, text="Разложите монеты в один слой с видимыми зазорами. При сомнении пересчитайте всю порцию.",
                  wraplength=380).grid(row=12, column=0, columnspan=2, sticky="w", pady=6)
        self.button(box, "Подтвердить и записать", self.confirm).grid(
            row=13, column=0, columnspan=2, sticky="ew")
        self.button(box, "Следующая порция", self.next_portion).grid(
            row=14, column=0, columnspan=2, sticky="ew", pady=4)
        for var in [self.vreceipt, self.vportion, self.vhouse, self.voperator, self.vdirection, self.vnote]:
            var.trace_add("write", lambda *_: self.vchecked.set(False))
        self.update_mode()

    def build_calibration(self):
        box = self.calibrate
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text="Снимите пустое поле. Укажите четыре угла рабочего прямоугольника и его размер.",
                  wraplength=380).grid(row=0, column=0, columnspan=2, sticky="w")
        self.field(box, 1, "Ширина, мм", self.vwidth)
        self.field(box, 2, "Высота, мм", self.vheight)
        self.button(box, "Отметить четыре угла", self.choose_corners).grid(
            row=3, column=0, columnspan=2, sticky="ew", pady=4)
        self.button(box, "Создать/заменить калибровку поля", self.create_model).grid(
            row=4, column=0, columnspan=2, sticky="ew", pady=4)
        ttk.Separator(box).grid(row=5, column=0, columnspan=2, sticky="ew", pady=6)
        self.field(box, 6, "Номинал образца", self.vdenom, tuple(map(str, DENOMS)))
        self.field(box, 7, "Сторона", self.vside, ("лицо", "оборот"))
        self.button(box, "Добавить образец с текущего кадра", self.choose_sample).grid(
            row=8, column=0, columnspan=2, sticky="ew", pady=4)
        self.cal_summary = ttk.Label(box, wraplength=370, justify="left")
        self.cal_summary.grid(row=9, column=0, columnspan=2, sticky="w", pady=5)

    def build_journal(self):
        self.list = tk.Listbox(self.journal, height=16, exportselection=False)
        self.list.pack(fill="both", expand=True)
        ttk.Label(self.journal, text="Квитанция / порция · дом · сумма · статус отправки",
                  wraplength=380).pack(anchor="w", pady=4)
        for label, action in (
            ("Обновить журнал", self.refresh_journal), ("Сторно выбранной строки", self.reverse),
            ("Выгрузить три CSV…", self.export), ("Резервная копия SQLite…", self.backup),
        ):
            self.button(self.journal, label, action).pack(fill="x", pady=2)

    def refresh_houses(self):
        self.house_codes = {f"{code} · {name}": code for code, name in self.ledger.houses()}
        self.house_combo.configure(values=tuple(self.house_codes))

    def add_house(self):
        code = simpledialog.askstring("Новый дом", "ID дома", parent=self.root)
        if code is None:
            return
        name = simpledialog.askstring("Новый дом", "Название дома", parent=self.root)
        if name is not None:
            code = self.ledger.add_house(code, name)
            self.refresh_houses()
            self.vhouse.set(next(label for label, key in self.house_codes.items() if key == code))

    def update_mode(self):
        self.vchecked.set(False)
        mode = "normal" if self.vmethod.get() == "вручную" else "readonly"
        for field in self.count_fields:
            field.configure(state=mode)
        if self.vmethod.get() == "вручную":
            self.result = None
            for var in self.vcounts:
                var.set("0")
            self.status.set("Введите полный ручной пересчёт всей порции и причину.")
        elif self.result is None:
            for var in self.vcounts:
                var.set("0")
        self.update_total()

    def update_total(self):
        self.vchecked.set(False)
        try:
            counts = [int(var.get()) for var in self.vcounts]
            if any(number < 0 for number in counts):
                raise ValueError()
            self.summary.set(f"{sum(counts)} монет · {total(counts)} ньюкоинов")
        except ValueError:
            self.summary.set("Проверьте количества")

    def set_frame(self, frame):
        self.preview = False
        self.frame = frame
        self.display_frame = frame
        self.points = []
        self.select_corners = False
        self.sample_target = None
        self.result = None
        self.vchecked.set(False)
        if self.vmethod.get() == "камера":
            for var in self.vcounts:
                var.set("0")
        self.render()

    def open_camera(self):
        index = int(self.vcamera.get())
        if index < 0:
            raise ValueError("Укажите неотрицательный номер камеры.")
        if self.camera and not self.camera.error:
            raise ValueError("Камера уже открыта. Для смены устройства перезапустите кассу.")
        if self.camera:
            self.camera.stop()
        self.camera = Camera(index)
        self.set_frame(None)
        self.preview = True
        self.status.set("Открываем камеру. Для подсчёта или калибровки снимите устойчивый кадр.")

    def capture(self):
        if not self.camera:
            raise ValueError("Сначала откройте камеру.")
        self.set_frame(self.camera.snapshot())
        self.status.set("Свежий кадр зафиксирован.")

    def open_photo(self):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[
            ("Изображения", "*.png *.jpg *.jpeg *.bmp"), ("Все файлы", "*.*")])
        if path:
            self.set_frame(load_image(path))
            self.status.set("Фото загружено. Проверьте соответствие калибровке и раскладку.")

    def save_photo(self):
        if self.display_frame is None or self.preview:
            raise ValueError("Сначала зафиксируйте кадр.")
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".png",
                                            filetypes=[("PNG", "*.png")])
        if path:
            save_image(path, self.display_frame)

    def render(self):
        self.canvas.delete("all")
        frame = self.display_frame
        if frame is None:
            self.canvas.create_text(18, 18, anchor="nw", fill="white", text="Здесь появится кадр")
            return
        h, w = frame.shape[:2]
        scale = min(max(1, self.canvas.winfo_width()) / w, max(1, self.canvas.winfo_height()) / h)
        ww, hh = max(1, round(w * scale)), max(1, round(h * scale))
        x0 = (self.canvas.winfo_width() - ww) / 2
        y0 = (self.canvas.winfo_height() - hh) / 2
        rgb = cv2.cvtColor(cv2.resize(frame, (ww, hh), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        ppm = f"P6\n{ww} {hh}\n255\n".encode() + rgb.tobytes()
        self.tk_frame = tk.PhotoImage(data=ppm, format="PPM")
        self.canvas.create_image(x0, y0, anchor="nw", image=self.tk_frame)
        self.display_geometry = x0, y0, scale, ww, hh
        if frame is self.frame:
            for idx, (x, y) in enumerate(self.points, 1):
                x, y = x0 + scale * x, y0 + scale * y
                self.canvas.create_oval(x-5, y-5, x+5, y+5, fill="#f9d357")
                self.canvas.create_text(x+13, y-9, text=str(idx), fill="#f9d357")

    def require_frame(self):
        if self.frame is None or self.preview:
            raise ValueError("Сначала снимите кадр или откройте фото.")

    def choose_corners(self):
        self.require_frame()
        self.points = []
        self.sample_target = None
        self.select_corners = True
        self.display_frame = self.frame
        self.render()
        self.status.set("Щёлкните углы в порядке: верхний левый, верхний правый, нижний правый, нижний левый.")

    def choose_sample(self):
        self.require_frame()
        if not self.model:
            raise ValueError("Сначала создайте калибровку поля.")
        self.select_corners = False
        self.sample_target = int(self.vdenom.get()), "front" if self.vside.get() == "лицо" else "back"
        self.display_frame = self.frame
        self.render()
        self.status.set("Щёлкните внутри изолированной монеты выбранного номинала и стороны.")

    def on_canvas(self, event):
        if self.frame is None or self.display_frame is not self.frame:
            return
        x0, y0, scale, width, height = self.display_geometry
        if not (0 <= event.x - x0 < width and 0 <= event.y - y0 < height):
            return
        x, y = (event.x - x0) / scale, (event.y - y0) / scale
        if self.sample_target:
            def save_sample():
                area = self.model.add_sample(self.frame, *self.sample_target, x, y)
                self.model.save(self.profile)
                self.sample_target = None
                self.result = None
                self.vchecked.set(False)
                self.refresh_calibration()
                self.status.set(f"Образец сохранён · {area:.1f} мм².")
            self.safe(save_sample)
        elif getattr(self, "select_corners", False) and len(self.points) < 4:
            self.points.append((x, y))
            self.render()
            if len(self.points) == 4:
                self.status.set("Углы отмечены. Укажите размеры и создайте калибровку поля.")

    def create_model(self):
        self.require_frame()
        if len(self.points) != 4:
            raise ValueError("Отметьте четыре угла пустого поля.")
        if self.model and not messagebox.askyesno("Новая калибровка",
                "Заменить поле и все его образцы?", parent=self.root):
            return
        model = VisionModel.create(self.frame, self.points, float(self.vwidth.get().replace(",", ".")),
                                   float(self.vheight.get().replace(",", ".")))
        model.save(self.profile)
        self.model = model
        self.result = None
        self.vchecked.set(False)
        self.points = []
        self.select_corners = False
        self.refresh_calibration()
        self.render()
        self.status.set("Поле сохранено. Добавьте образцы пяти номиналов по обеим сторонам.")

    def refresh_calibration(self):
        if not self.model:
            self.cal_summary.configure(text="Поле ещё не откалибровано.")
            return
        rows = self.model.calibration_summary()
        lines = ["Образцы: лицо / оборот"]
        for d, info in rows.items():
            area = ""
            if info["area_min_mm2"] is not None:
                area = f' · {info["area_min_mm2"]:.0f}–{info["area_max_mm2"]:.0f} мм²'
            lines.append(f'{d}: {info["front"]} / {info["back"]}{area}')
        lines.append("Готова к проверке" if self.model.calibrated else "Добавьте образцы, проверьте разделимость")
        self.cal_summary.configure(text="\n".join(lines))

    def analyze(self):
        if self.preview:
            self.capture()
        self.require_frame()
        if not self.model:
            raise ValueError("Создайте калибровку поля и добавьте образцы.")
        result = self.model.analyze(self.frame)
        self.result = result
        self.counted_frame = self.frame
        self.display_frame = result.annotated
        self.vmethod.set("камера")
        self.update_mode()
        for d, var in zip(DENOMS, self.vcounts):
            var.set(str(result.counts.get(d, 0)))
        self.render()
        if result.ready:
            self.status.set("Результат готов к сверке. Осмотрите раскладку и проверьте разметку.")
        else:
            reasons = list(result.issues) + [f"№{d.number}: {d.reason}" for d in result.detections if d.reason]
            self.status.set("Автоподтверждение закрыто. " + " · ".join(reasons[:4])
                            + " Разложите заново или пересчитайте вручную.")

    def confirm(self):
        if not self.vchecked.get():
            raise ValueError("Сначала отметьте, что сверили порцию.")
        method = self.vmethod.get()
        if method == "камера" and (not self.result or not self.result.ready):
            raise ValueError("Камера не дала подтверждаемого результата. Пересчитайте всю порцию.")
        house = self.house_codes.get(self.vhouse.get())
        if not house:
            raise ValueError("Выберите торговый дом.")
        receipt = identifier(self.vreceipt.get())
        portion = int(self.vportion.get())
        if method == "камера" and self.counted_frame is self.saved_frame and (receipt, portion) != self.saved_portion:
            raise ValueError("Этот кадр уже записан. Снимите или откройте новый кадр для новой порции.")
        counts = counts_tuple(int(var.get()) for var in self.vcounts)
        profile = hashlib.sha256(self.profile.read_bytes()).hexdigest()[:16] if method == "камера" else ""
        key, created = self.ledger.confirm(receipt, portion, house,
                                           self.vdirection.get(), counts, self.voperator.get(), method,
                                           self.vnote.get(), profile)
        if method == "камера":
            self.saved_frame = self.counted_frame
            self.saved_portion = receipt, portion
        self.vchecked.set(False)
        self.refresh_journal()
        self.status.set(("Сохранено локально. " if created else "Квитанция уже была записана. ") + key)

    def next_portion(self):
        self.vportion.set(str(int(self.vportion.get()) + 1))
        self.set_frame(None)
        if self.vmethod.get() == "вручную":
            for var in self.vcounts:
                var.set("0")
            self.vnote.set("")
        self.status.set("Освободите поле перед следующей порцией.")
        self.preview = self.camera is not None

    def refresh_journal(self):
        self.rows = self.ledger.entries()
        self.list.delete(0, "end")
        for row in self.rows:
            amount = total(signed_counts(row))
            self.list.insert("end", f'{row["receipt"]}/{row["portion"]} · {row["house_id"]} · '
                             f'{amount} · {STATUSES[row["status"]]}')
        if self.rows:
            self.list.see("end")

    def reverse(self):
        selected = self.list.curselection()
        if not selected:
            raise ValueError("Выберите исходную запись.")
        note = simpledialog.askstring("Сторно", "Причина сторно", parent=self.root)
        if note is not None:
            row = self.rows[selected[0]]
            if not messagebox.askyesno("Сторно", f'Сторнировать {row["receipt"]}/{row["portion"]}?',
                                       parent=self.root):
                return
            key, _ = self.ledger.reverse(row["entry_id"], self.voperator.get(), note)
            self.refresh_journal()
            self.status.set("Сторно сохранено локально. " + key)

    def export(self):
        directory = filedialog.askdirectory(parent=self.root)
        if directory:
            names = ("operations.csv", "denominations.csv", "houses.csv")
            already_exists = any((Path(directory) / name).exists() for name in names)
            if already_exists and not messagebox.askyesno(
                    "Выгрузка", "Заменить существующие CSV в выбранной папке?", parent=self.root):
                return
            export_csv(self.ledger, directory)
            self.status.set("CSV выгружены.")

    def backup(self):
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".sqlite3")
        if path:
            self.ledger.backup(path)
            self.status.set("Резервная копия сохранена.")

    def start_sync(self):
        try:
            sheets = GoogleSheets.from_environment()
        except ValueError as exc:
            self.sync_status.set(str(exc) + " Касса работает локально.")
            return
        if sheets is None:
            return

        def worker():
            while not self.sync_stop.is_set():
                try:
                    self.sync_messages.put(sync_once(self.ledger, sheets))
                except Exception:
                    self.sync_messages.put("Отправка временно недоступна. Касса работает локально.")
                self.sync_stop.wait(12)

        threading.Thread(target=worker, daemon=True).start()

    def tick(self):
        if self.preview and self.camera:
            if self.camera.error:
                self.status.set(self.camera.error)
                self.preview = False
            elif (latest := self.camera.latest()) is not None:
                self.display_frame = latest
                self.render()
        try:
            update = self.sync_messages.get_nowait()
        except queue.Empty:
            pass
        else:
            pending = sum(r["status"] != "sent" for r in self.ledger.entries())
            self.sync_status.set(f"{update} Без подтверждения Google: {pending}.")
        self.root.after(180, self.tick)

    def close(self):
        self.sync_stop.set()
        if self.camera:
            self.camera.stop()
        self.root.destroy()
