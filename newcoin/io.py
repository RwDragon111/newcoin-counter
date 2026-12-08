"""Чтение фотографий с поддержкой русских путей Windows."""
from pathlib import Path
import cv2
import numpy as np


def load_image(path):
    image = cv2.imdecode(np.frombuffer(Path(path).read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Файл не распознан как изображение.")
    return image


def save_image(path, image):
    ok, data = cv2.imencode(".png", image)
    if not ok:
        raise ValueError("Не удалось сохранить изображение.")
    Path(path).write_bytes(data.tobytes())
