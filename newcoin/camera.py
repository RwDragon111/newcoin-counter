"""Фоновый захват свежих кадров."""
import threading
import time

import cv2


class Camera:
    def __init__(self, index):
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.frames = []
        self.error = ""
        self.thread = threading.Thread(target=self._run, args=(index,), daemon=True)
        self.thread.start()

    def _run(self, index):
        capture = cv2.VideoCapture(index)
        try:
            if not capture.isOpened():
                self.error = "Камера недоступна. Проверьте номер и разрешения Windows."
                return
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
            capture.set(cv2.CAP_PROP_FPS, 30)
            last_sample = 0.0
            while not self.closed.is_set():
                ok, frame = capture.read()
                if not ok:
                    self.error = "Камера перестала передавать кадры."
                    return
                now = time.monotonic()
                if now - last_sample >= 0.075:
                    small = cv2.cvtColor(cv2.resize(frame, (240, 135), interpolation=cv2.INTER_AREA),
                                         cv2.COLOR_BGR2GRAY)
                    with self.lock:
                        self.frames = (self.frames + [(now, frame, small)])[-3:]
                    last_sample = now
        finally:
            capture.release()

    def latest(self):
        with self.lock:
            return self.frames[-1][1] if self.frames else None

    def snapshot(self):
        if self.error:
            raise ValueError(self.error)
        with self.lock:
            frames = list(self.frames)
        if len(frames) < 3 or time.monotonic() - frames[-1][0] > 0.6:
            raise ValueError("Нет свежих кадров. Подождите или проверьте подключение камеры.")
        for (_, _, a), (_, _, b) in zip(frames, frames[1:]):
            delta = cv2.absdiff(a, b)
            if cv2.mean(delta)[0] > 2 or cv2.countNonZero(cv2.threshold(delta, 18, 255, cv2.THRESH_BINARY)[1]) > 110:
                raise ValueError("Кадр меняется. Уберите руки и повторите.")
        return frames[-1][1]

    def stop(self):
        self.closed.set()
